"""
Alexa TTS Manager for MiLumoHomeKit
Sends text-to-speech announcements to Amazon Echo devices
using the alexa-remote2 Node.js library via scripts/alexa-tts/speak.js.
"""

import json
import logging
import os
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

UTC = timezone.utc

DEFAULT_SCRIPT_PATH = Path("scripts/alexa-tts/speak.js")
DEFAULT_COOKIE_PATH = Path("config/alexa_tts_cookie.json")
# Node hard-timeout is ~120s (Pi cold cookie refresh); keep Python slightly above that.
SUBPROCESS_TIMEOUT_S = 130


class AlexaTTSManager:
    def __init__(
        self,
        script_path: Optional[Path] = None,
        config_path: Optional[Path] = None,
    ):
        self.script_path = script_path or DEFAULT_SCRIPT_PATH
        self.config_path = config_path or Path("config/alexa_tts.json")
        self.config: Dict[str, Any] = {
            "enabled": False,
            "email": "",
            "password": "",
            "default_device": "",
            "language": "en-US",
            "amazon_page": "",
            "cookie_path": str(DEFAULT_COOKIE_PATH),
            "bluetooth": False,
            # Legacy typo kept for backward compatibility with existing configs.
            "bluestooth": False,
            "method": "speak",
        }
        self.node_path: Optional[str] = None
        self.last_success_at: Optional[float] = None
        self.last_error_at: Optional[float] = None
        self.last_error: Optional[str] = None
        self.session_ok: Optional[bool] = None  # None=unknown, True/False after probe
        self._load_config()
        self._find_node()

    def _load_config(self) -> None:
        if not self.config_path.exists():
            self._save_config()
            logger.info("Created default Alexa TTS config at %s", self.config_path)
            return
        try:
            with open(self.config_path) as f:
                loaded = json.load(f)
            self.config.update(loaded)
            # Normalize legacy key.
            if "bluetooth" not in loaded and loaded.get("bluestooth") is not None:
                self.config["bluetooth"] = bool(loaded.get("bluestooth"))
            logger.info(
                "Alexa TTS config loaded: enabled=%s device=%s",
                self.config.get("enabled"),
                self.config.get("default_device"),
            )
        except Exception as e:
            logger.error("Failed to load Alexa TTS config: %s", e)

    def _save_config(self) -> None:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.config_path, "w") as f:
            json.dump(self.config, f, indent=2)
            f.write("\n")

    def _find_node(self) -> None:
        """Locate the Node.js binary even when systemd has a minimal PATH.

        User-level installs live under ``~/.local/bin``; systemd does not put
        that on PATH unless the unit sets it. Prefer absolute candidates so TTS
        keeps working after deploys that forget the PATH Environment line.
        """
        candidates: List[str] = []
        for env_key in ("MILUMO_NODE_PATH", "NODE_BINARY"):
            raw = (os.environ.get(env_key) or "").strip()
            if raw:
                candidates.append(raw)
        which = shutil.which("node")
        if which:
            candidates.append(which)
        home = Path.home()
        candidates.extend(
            [
                str(home / ".local" / "bin" / "node"),
                str(home / ".nvm" / "current" / "bin" / "node"),
                "/usr/local/bin/node",
                "/usr/bin/node",
            ]
        )

        self.node_path = None
        seen = set()
        for candidate in candidates:
            if not candidate or candidate in seen:
                continue
            seen.add(candidate)
            path = Path(candidate).expanduser()
            try:
                if path.is_file() and os.access(path, os.X_OK):
                    self.node_path = str(path.resolve())
                    break
            except OSError:
                continue

        if not self.node_path:
            logger.warning(
                "Node.js not found (PATH=%s). Alexa TTS will be unavailable. "
                "Install Node.js under ~/.local/bin or set MILUMO_NODE_PATH, "
                "and ensure systemd Environment=PATH includes ~/.local/bin.",
                os.environ.get("PATH", ""),
            )
            return

        logger.info("Alexa TTS using Node.js at %s", self.node_path)
        script_abspath = self.script_path.resolve()
        if not script_abspath.exists():
            logger.warning(
                "Alexa TTS script not found at %s. Run: cd scripts/alexa-tts && npm install",
                script_abspath,
            )
            self.node_path = None

    def _cookie_path(self) -> Path:
        raw = self.config.get("cookie_path") or str(DEFAULT_COOKIE_PATH)
        return Path(raw)

    def _has_credentials(self) -> bool:
        email = bool(self.config.get("email"))
        password = bool(self.config.get("password"))
        cookie_exists = self._cookie_path().exists()
        return (email and password) or cookie_exists

    def is_available(self) -> bool:
        if not self.config.get("enabled"):
            return False
        if not self.node_path:
            return False
        if not self._has_credentials():
            logger.warning(
                "Alexa TTS: no email/password and no cookie at %s",
                self._cookie_path(),
            )
            return False
        return True

    def _build_payload(
        self,
        text: Optional[str] = None,
        device: Optional[str] = None,
        language: Optional[str] = None,
        *,
        auth_only: bool = False,
        proxy: bool = False,
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "email": self.config.get("email") or "",
            "password": self.config.get("password") or "",
            "device": device if device is not None else self.config.get("default_device", ""),
            "language": language or self.config.get("language", "en-US"),
            "bluetooth": bool(
                self.config.get("bluetooth", self.config.get("bluestooth", False))
            ),
            "cookie_path": str(self._cookie_path().resolve()),
            "method": self.config.get("method") or "speak",
            "auth_only": auth_only,
            "proxy": proxy,
        }
        if text is not None:
            payload["text"] = text
        amazon_page = self.config.get("amazon_page") or ""
        if amazon_page:
            payload["amazon_page"] = amazon_page
        return payload

    @staticmethod
    def _fix_mojibake(text: str) -> str:
        """Repair common UTF-8-as-latin1 device names (e.g. '2Âº' -> '2º')."""
        if not text or "Â" not in text and "Ã" not in text:
            return text
        try:
            return text.encode("latin-1").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            return text.replace("Âº", "º").replace("Â", "")

    def _run_node(self, payload: Dict[str, Any], timeout: int = SUBPROCESS_TIMEOUT_S) -> Dict[str, Any]:
        if not self.node_path:
            return {"success": False, "error": "Node.js not available"}

        env = os.environ.copy()
        env.setdefault("LANG", "C.UTF-8")
        env.setdefault("LC_ALL", "C.UTF-8")
        env.setdefault("NODE_OPTIONS", "")

        result = subprocess.run(
            [self.node_path, str(self.script_path.resolve())],
            input=json.dumps(payload, ensure_ascii=False),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=env,
        )

        if result.stderr:
            # speak.js logs progress/auth hints on stderr.
            for line in result.stderr.strip().splitlines()[-20:]:
                logger.debug("Alexa TTS node: %s", line)

        output = result.stdout.strip()
        if not output:
            err = result.stderr.strip() or f"exit code {result.returncode}"
            return {"success": False, "error": f"no JSON output from speak.js: {err}"}

        # speak.js prints one JSON object; take the last non-empty line in case of noise.
        last_line = output.splitlines()[-1]
        return json.loads(last_line)

    def speak(
        self,
        text: str,
        device: Optional[str] = None,
        language: Optional[str] = None,
        method: Optional[str] = None,
    ) -> bool:
        if not self.is_available():
            logger.error("Cannot send TTS: Alexa TTS not configured or Node.js unavailable")
            return False

        payload = self._build_payload(text=text, device=device, language=language)
        if method:
            payload["method"] = method

        try:
            parsed = self._run_node(payload)
            if parsed.get("success"):
                logger.info(
                    "Alexa TTS sent: '%s' -> %s",
                    text[:60],
                    payload.get("device") or "(default)",
                )
                self._mark_success()
                return True
            error = parsed.get("error", "Unknown error")
            logger.error("Alexa TTS failed: %s", error)
            if parsed.get("available_devices"):
                logger.error("Available devices: %s", parsed["available_devices"])
            self._mark_error(error)
            return False

        except subprocess.TimeoutExpired:
            logger.error(
                "Alexa TTS: Node.js script timed out after %ss. "
                "First-time Amazon login may need a browser proxy: "
                "set proxy via authenticate() or PUT /tts/auth",
                SUBPROCESS_TIMEOUT_S,
            )
            self._mark_error(f"timeout after {SUBPROCESS_TIMEOUT_S}s")
            return False
        except json.JSONDecodeError as e:
            logger.error("Alexa TTS: failed to parse output: %s", e)
            self._mark_error(f"json parse: {e}")
            return False
        except FileNotFoundError:
            logger.error("Alexa TTS: Node.js not found at %s", self.node_path)
            self.node_path = None
            self._mark_error("node not found")
            return False
        except Exception as e:
            logger.error("Alexa TTS: unexpected error: %s", e)
            self._mark_error(str(e))
            return False

    def authenticate(
        self,
        proxy: bool = True,
        timeout: int = 300,
        proxy_ip: Optional[str] = None,
        proxy_port: int = 3001,
    ) -> Dict[str, Any]:
        """
        Obtain/refresh the Amazon cookie.

        When proxy=True (recommended for first login), speak.js opens a local
        HTTP proxy; open the printed URL in a browser, complete Amazon login
        (incl. 2FA), and the cookie is saved for later headless TTS calls.

        proxy_ip must be reachable from the browser you use to sign in
        (e.g. the Pi LAN IP like 192.168.88.240, not 127.0.0.1, if browsing
        from another machine).
        """
        if not self.node_path:
            return {"success": False, "error": "Node.js not available"}
        if not self.config.get("email") and not self._cookie_path().exists():
            return {
                "success": False,
                "error": "email required for first-time authentication",
            }

        payload = self._build_payload(auth_only=True, proxy=proxy)
        if proxy_ip:
            payload["proxy_ip"] = proxy_ip
        payload["proxy_port"] = int(proxy_port)
        try:
            result = self._run_node(payload, timeout=timeout)
            if result.get("success"):
                self._mark_success()
            else:
                self._mark_error(result.get("error") or "auth failed")
            return result
        except subprocess.TimeoutExpired:
            host = proxy_ip or "127.0.0.1"
            err = (
                f"Authentication timed out after {timeout}s. "
                f"Open http://{host}:{proxy_port}/ and finish Amazon login."
            )
            self._mark_error(err)
            return {"success": False, "error": err}
        except Exception as e:
            self._mark_error(str(e))
            return {"success": False, "error": str(e)}

    def list_devices(self, timeout: int = 60) -> Dict[str, Any]:
        """
        Return Echo device names known to Amazon for this account.

        Uses the saved cookie (no proxy). speak.js auth_only mode initializes
        the remote session and returns the device list without speaking.
        """
        if not self.node_path:
            return {"success": False, "error": "Node.js not available", "devices": []}
        if not self._cookie_path().exists() and not (
            self.config.get("email") and self.config.get("password")
        ):
            return {
                "success": False,
                "error": "No Alexa cookie or credentials. Run POST /alexa/say/auth first.",
                "devices": [],
            }

        payload = self._build_payload(auth_only=True, proxy=False)
        try:
            parsed = self._run_node(payload, timeout=timeout)
        except subprocess.TimeoutExpired:
            return {
                "success": False,
                "error": f"Device list timed out after {timeout}s",
                "devices": [],
            }
        except Exception as e:
            return {"success": False, "error": str(e), "devices": []}

        raw = parsed.get("devices") or parsed.get("available_devices") or []
        # Prefer title-case / mixed names; drop pure-lowercase duplicates.
        devices: List[str] = []
        seen = set()
        skip = {"this device", "este dispositivo"}
        for name in raw:
            n = self._fix_mojibake(str(name).strip())
            if not n or n.lower() in skip:
                continue
            key = n.lower()
            if key in seen:
                continue
            seen.add(key)
            devices.append(n)

        if parsed.get("success") or devices:
            self._mark_success()
            return {
                "success": True,
                "devices": devices,
                "default_device": self.config.get("default_device") or "",
                "cookie_path": str(self._cookie_path()),
            }
        err = parsed.get("error") or "No devices returned"
        self._mark_error(err)
        return {
            "success": False,
            "error": err,
            "devices": devices,
        }

    def _mark_success(self) -> None:
        self.last_success_at = time.time()
        self.last_error = None
        self.session_ok = True

    def _mark_error(self, error: str) -> None:
        self.last_error_at = time.time()
        self.last_error = str(error)[:500]
        # Auth-ish failures mark session bad; transient timeouts keep unknown.
        lowered = self.last_error.lower()
        # Device-name mismatches are not cookie/session failures.
        if "unknown device" in lowered or "serial number" in lowered:
            return
        if any(
            token in lowered
            for token in (
                "auth",
                "cookie",
                "login",
                "unauthorized",
                "timeout tip",
                "need proxy",
            )
        ):
            self.session_ok = False

    def get_status(self) -> Dict[str, Any]:
        cookie_path = self._cookie_path()
        cookie_present = cookie_path.exists()
        cookie_mtime = None
        cookie_age_days = None
        if cookie_present:
            try:
                cookie_mtime = cookie_path.stat().st_mtime
                cookie_age_days = max(0.0, (time.time() - cookie_mtime) / 86400.0)
            except OSError:
                pass

        def _iso(ts: Optional[float]) -> Optional[str]:
            if ts is None:
                return None
            return (
                datetime.fromtimestamp(ts, UTC)
                .replace(microsecond=0)
                .isoformat()
                .replace("+00:00", "Z")
            )

        return {
            "available": self.is_available(),
            "configured": bool(self.config.get("enabled")),
            "node_installed": self.node_path is not None,
            "script_exists": self.script_path.resolve().exists(),
            "default_device": self.config.get("default_device", ""),
            "cookie_path": str(cookie_path),
            "cookie_present": cookie_present,
            "cookie_mtime": _iso(cookie_mtime),
            "cookie_age_days": round(cookie_age_days, 2) if cookie_age_days is not None else None,
            "has_email": bool(self.config.get("email")),
            "language": self.config.get("language", "en-US"),
            "amazon_page": self.config.get("amazon_page") or "",
            "session_ok": self.session_ok,
            "last_success_at": _iso(self.last_success_at),
            "last_error_at": _iso(self.last_error_at),
            "last_error": self.last_error,
            "needs_renewal": bool(
                not cookie_present
                or self.session_ok is False
                or (cookie_age_days is not None and cookie_age_days >= 28)
            ),
        }

    def get_config(self) -> Dict[str, Any]:
        safe = dict(self.config)
        if safe.get("password"):
            safe["password"] = "********"
        return safe

    def update_config(self, updates: Dict[str, Any]) -> None:
        valid_keys = {
            "enabled",
            "email",
            "password",
            "default_device",
            "language",
            "amazon_page",
            "cookie_path",
            "bluetooth",
            "bluestooth",
            "method",
        }
        for key, value in updates.items():
            if key not in valid_keys:
                continue
            if key == "enabled":
                self.config[key] = bool(value)
            elif key in ("bluetooth", "bluestooth"):
                flag = bool(value)
                self.config["bluetooth"] = flag
                self.config["bluestooth"] = flag  # keep legacy field in sync
            elif key == "method":
                method = str(value).strip().lower()
                self.config[key] = method if method in ("speak", "announcement") else "speak"
            elif key in (
                "email",
                "password",
                "default_device",
                "language",
                "amazon_page",
                "cookie_path",
            ):
                self.config[key] = str(value)
        self._save_config()
        logger.info("Alexa TTS config updated")
