# Userscripts (Tampermonkey)

Static `.user.js` files published by the MiLumoHomeKit REST API.

## How it works

The existing Flask process (port 8081, Cloudflare tunnel `alexaapi.gic.mx`) serves:

| URL | Purpose |
|-----|---------|
| `GET /tm/<TM_SCRIPTS_TOKEN>/` | JSON index of scripts |
| `GET /tm/<TM_SCRIPTS_TOKEN>/scripts/<name>.user.js` | One script (headers rewritten) |
| `GET /tm/<TM_SCRIPTS_TOKEN>/export.zip` | All scripts as a Tampermonkey import zip |

When a script is served, `@downloadURL` and `@updateURL` are rewritten to the Pi URL so Tampermonkey keeps updating from here.

## Configure on the Pi

In `config/milumo.env` (not committed):

```bash
TM_SCRIPTS_TOKEN=long-random-hex-here
TM_PUBLIC_BASE_URL=https://alexaapi.gic.mx
# optional override:
# TM_SCRIPTS_DIR=/home/pi/MiLumoHomeKit/userscripts
```

Generate a token:

```bash
openssl rand -hex 24
```

Restart the service after changing env.

## Sync scripts from your Mac

From the MiLumoHomeKit repo (sibling of `tampermonkeyDaniel`):

```bash
./sync_userscripts_to_pi.sh
```

Or set `TAMPERMONKEY_SCRIPTS_DIR` if the source folder is elsewhere.

## Install into Chrome / Tampermonkey

1. Open once (while you know the secret URL):  
   `https://alexaapi.gic.mx/tm/<TOKEN>/export.zip`
2. Tampermonkey dashboard → **Utilities** → **Import from file** → choose the zip.
3. Later updates: push scripts to the Pi (`sync_userscripts_to_pi.sh`), bump `@version` in each changed script, then **Check for userscript updates**.

This directory is intentionally not filled from git with personal scripts; deploy copies them onto the Pi.
