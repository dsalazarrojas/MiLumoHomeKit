#!/usr/bin/env node
/**
 * Alexa TTS bridge for MiLumoHomeKit.
 *
 * Reads a JSON command from stdin or first argument:
 *   {
 *     "email": "...",
 *     "password": "...",
 *     "device": "Echo name",
 *     "text": "Hello",
 *     "language": "es-MX",
 *     "amazon_page": "amazon.com.mx",   // optional, inferred from language
 *     "cookie_path": "/path/to/cookie.json",  // optional, for session reuse
 *     "method": "speak",               // optional: speak | announcement
 *     "auth_only": false,              // optional: only obtain/refresh cookie
 *     "proxy": false,                  // optional: open browser-login proxy
 *     "proxy_port": 3001,
 *     "proxy_ip": "127.0.0.1"
 *   }
 *
 * Uses alexa-remote2 correctly:
 *   - init(options, callback)   — there is NO login()
 *   - sendSequenceCommand(device, 'speak'|'announcement', text, callback)
 *     — there is NO announce()
 *
 * Outputs a single JSON line to stdout:
 *   { "success": true }
 *   { "success": false, "error": "..." }
 *
 * Auth notes:
 * Amazon usually blocks pure email/password logins (2FA/captcha). Prefer
 * cookie reuse: first successful auth writes cookie_path; later runs use it.
 * For first-time setup set "proxy": true and open the printed URL once.
 */

const fs = require("fs");
const path = require("path");
const AlexaRemote = require("alexa-remote2");

const DEFAULT_COOKIE_PATH = path.join(__dirname, ".alexa-cookie.json");
// Default for TTS send. Cold init on a Pi (cookie refresh + device enum)
// routinely takes 45–70s; keep headroom so first speak after restart works.
// Auth/proxy browser login needs much longer.
const HARD_TIMEOUT_MS = 120000;
const AUTH_TIMEOUT_MS = 10 * 60 * 1000;

function getInput() {
  if (process.argv[2]) {
    try {
      return JSON.parse(process.argv[2]);
    } catch {
      return null;
    }
  }
  return null;
}

function readStdin() {
  return new Promise((resolve) => {
    // If no stdin is piped (TTY), don't hang waiting for EOF.
    if (process.stdin.isTTY) {
      resolve(null);
      return;
    }
    const chunks = [];
    process.stdin.setEncoding("utf8");
    process.stdin.on("data", (chunk) => chunks.push(chunk));
    process.stdin.on("end", () => {
      const raw = chunks.join("").trim();
      if (!raw) {
        resolve(null);
        return;
      }
      try {
        resolve(JSON.parse(raw));
      } catch {
        resolve(null);
      }
    });
    process.stdin.on("error", () => resolve(null));
  });
}

function fail(message, extra) {
  const payload = { success: false, error: message };
  if (extra && typeof extra === "object") Object.assign(payload, extra);
  console.log(JSON.stringify(payload));
  process.exit(1);
}

function ok(extra) {
  const payload = { success: true };
  if (extra && typeof extra === "object") Object.assign(payload, extra);
  console.log(JSON.stringify(payload));
  process.exit(0);
}

function languageToAmazonPage(language) {
  const lang = String(language || "").toLowerCase();
  const map = {
    "en-us": "amazon.com",
    "en-gb": "amazon.co.uk",
    "en-ca": "amazon.ca",
    "en-au": "amazon.com.au",
    "es-mx": "amazon.com.mx",
    "es-es": "amazon.es",
    "pt-br": "amazon.com.br",
    "de-de": "amazon.de",
    "fr-fr": "amazon.fr",
    "it-it": "amazon.it",
    "ja-jp": "amazon.co.jp",
  };
  return map[lang] || "amazon.com";
}

function loadCookie(cookiePath) {
  try {
    if (!cookiePath || !fs.existsSync(cookiePath)) return null;
    const raw = fs.readFileSync(cookiePath, "utf8");
    const data = JSON.parse(raw);
    if (!data || typeof data !== "object") return null;
    return data;
  } catch {
    return null;
  }
}

function saveCookie(cookiePath, cookieData) {
  if (!cookiePath || !cookieData) return;
  try {
    fs.mkdirSync(path.dirname(cookiePath), { recursive: true });
    fs.writeFileSync(cookiePath, JSON.stringify(cookieData, null, 2) + "\n", {
      mode: 0o600,
    });
  } catch (err) {
    // Non-fatal: TTS can still succeed this run.
    console.error("Failed to save Alexa cookie:", err.message);
  }
}

function isProxyWaitingError(err) {
  const msg = (err && err.message) || String(err || "");
  // alexa-cookie2 intentionally callbacks once when the proxy is ready, e.g.:
  //   "Please open http://IP:PORT/ with your browser and login..."
  //   "You can try to get the cookie manually by opening http://..."
  // A second callback fires after the user finishes browser login.
  return (
    /open(?:ing)?\s+http:\/\//i.test(msg) ||
    /cookie will be output/i.test(msg) ||
    /Proxy-Server listening/i.test(msg)
  );
}

function promisifyInit(alexa, options) {
  return new Promise((resolve, reject) => {
    let settled = false;
    let waitingForProxyLogin = false;
    alexa.init(options, (err) => {
      if (settled) return;
      if (err && isProxyWaitingError(err)) {
        waitingForProxyLogin = true;
        console.error(String(err.message || err));
        console.error(
          "Waiting for browser Amazon login to finish (proxy stays open)..."
        );
        // Do not settle yet — prepareResult will call this callback again.
        return;
      }
      settled = true;
      if (err) {
        reject(err instanceof Error ? err : new Error(String(err)));
      } else {
        if (waitingForProxyLogin) {
          console.error("Browser login completed; cookie obtained.");
        }
        resolve();
      }
    });
  });
}

function promisifySequence(alexa, device, method, text) {
  return new Promise((resolve, reject) => {
    alexa.sendSequenceCommand(device, method, text, (err) => {
      if (err) {
        reject(err instanceof Error ? err : new Error(String(err)));
      } else {
        resolve();
      }
    });
  });
}

function listDeviceNames(alexa) {
  try {
    return Object.keys(alexa.names || {}).filter((n) => n && n === n.trim());
  } catch {
    return [];
  }
}

async function main() {
  let input = getInput();
  if (!input) {
    input = await readStdin();
  }
  if (!input || typeof input !== "object") {
    fail("Missing JSON input (stdin or argv[2])");
  }

  const text = input.text;
  const authOnly = Boolean(input.auth_only);
  if (!authOnly && !text) {
    fail("Missing required field: text (or set auth_only:true)");
  }

  const useProxyEarly = Boolean(input.proxy);
  const deadlineMs = Number(
    input.timeout_ms ||
      (authOnly || useProxyEarly ? AUTH_TIMEOUT_MS : HARD_TIMEOUT_MS)
  );
  // Hard deadline so a stuck Amazon proxy/login never freezes the bridge forever.
  const killer = setTimeout(() => {
    fail(
      `Timed out after ${deadlineMs}ms. ` +
        "Amazon login often needs a one-time browser proxy (set proxy:true), " +
        "or a saved cookie_path from a previous successful login."
    );
  }, deadlineMs);
  killer.unref?.();
  if (!input.email && !input.cookie && !input.cookie_path) {
    // Cookie file may still exist at default path.
  }

  const cookiePath = input.cookie_path || DEFAULT_COOKIE_PATH;
  const language = input.language || "en-US";
  const amazonPage =
    input.amazon_page || input.amazonPage || languageToAmazonPage(language);
  const method = input.method === "announcement" ? "announcement" : "speak";
  const useProxy = Boolean(input.proxy);
  const bluetooth = Boolean(
    input.bluetooth !== undefined ? input.bluetooth : input.bluestooth
  );

  const former = input.cookie || loadCookie(cookiePath);

  // Amazon's western OAuth always goes through amazon.com (even for .com.mx
  // accounts). Wrong proxy language (default de_DE) breaks post-2FA redirects
  // into /a/c/404 "¿Buscas algo?" pages.
  const baseAmazonPage =
    input.base_amazon_page || input.baseAmazonPage || "amazon.com";
  const proxyLanguage =
    input.proxy_language ||
    input.amazonPageProxyLanguage ||
    String(language).replace("-", "_");

  const options = {
    email: input.email || undefined,
    // Prefer browser login for proxy auth; password form often fails / is ignored.
    password: useProxy ? undefined : input.password || undefined,
    amazonPage,
    alexaServiceHost:
      input.alexa_service_host || input.alexaServiceHost || "alexa." + amazonPage,
    baseAmazonPage,
    acceptLanguage: language,
    amazonPageProxyLanguage: proxyLanguage,
    bluetooth,
    // Keep this false unless first-time browser login is requested.
    // With proxy disabled, failed auto-login fails fast instead of hanging.
    proxyOnly: useProxy,
    // alexa-cookie2 only starts the browser proxy when setupProxy is true.
    // (It reads this via the options object passed into generateAlexaCookie.)
    setupProxy: useProxy,
    proxyOwnIp: input.proxy_ip || input.proxyOwnIp || "127.0.0.1",
    proxyPort: Number(input.proxy_port || input.proxyPort || 3001),
    proxyListenBind: input.proxy_bind || "0.0.0.0",
    proxyLogLevel: input.proxy_log_level || (useProxy ? "info" : "warn"),
    useWsMqtt: false,
    cookieRefreshInterval: 0,
    logger: (msg) => {
      // Keep stdout clean for the Python JSON protocol; log to stderr.
      if (msg) console.error(String(msg));
    },
  };

  if (former) {
    // Prefer full registration data so cookie refresh works.
    if (former.localCookie || former.cookie || former.csrf) {
      options.formerRegistrationData = former;
      options.cookie = former;
    } else if (typeof former === "string") {
      options.cookie = former;
    }
  }

  if (
    !options.cookie &&
    !options.formerRegistrationData &&
    !useProxy &&
    !(options.email && options.password)
  ) {
    fail(
      "No credentials or cookie. Provide email/password, cookie_path, or proxy:true for browser login."
    );
  }
  if (useProxy && !options.email && !options.formerRegistrationData) {
    // Browser will collect password; email is still helpful for some flows.
    console.error(
      "Proxy auth: open the printed URL and sign in with your Amazon account in the browser."
    );
  }

  if (useProxy) {
    console.error(
      `Alexa auth proxy enabled on http://${options.proxyOwnIp}:${options.proxyPort}/ ` +
        "(open that URL in a browser, sign in to Amazon, then this script will finish)."
    );
  }

  const alexa = new AlexaRemote();

  try {
    await promisifyInit(alexa, options);

    // Persist cookie/registration data for subsequent runs.
    const toSave =
      alexa.cookieData ||
      (alexa.cookie
        ? { localCookie: alexa.cookie, cookie: alexa.cookie, csrf: alexa.csrf }
        : null);
    if (toSave) {
      saveCookie(cookiePath, toSave);
    }

    if (authOnly) {
      clearTimeout(killer);
      ok({
        message: "Authenticated; cookie saved",
        cookie_path: cookiePath,
        devices: listDeviceNames(alexa).slice(0, 50),
      });
    }

    const device = input.device || "";
    if (!device) {
      const devices = listDeviceNames(alexa);
      fail("Missing device name", {
        available_devices: devices.slice(0, 50),
      });
    }

    // Device names in alexa-remote2 are looked up case-insensitively via .names
    await promisifySequence(alexa, device, method, String(text));

    clearTimeout(killer);
    ok({ device, method });
  } catch (err) {
    clearTimeout(killer);
    const message = (err && err.message) || String(err);
    const devices = listDeviceNames(alexa);
    const hint =
      /cookie|auth|login|csrf|password|credential|captcha|2fa|otp/i.test(
        message
      )
        ? " Tip: run once with proxy:true (and open the printed URL) to create a cookie, then reuse cookie_path."
        : /unknown device/i.test(message) && devices.length
          ? ` Available devices: ${devices.slice(0, 20).join(", ")}`
          : "";
    fail(message + hint, devices.length ? { available_devices: devices.slice(0, 50) } : undefined);
  }
}

main().catch((err) => {
  fail((err && err.message) || String(err));
});
