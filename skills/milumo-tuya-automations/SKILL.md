---
name: milumo-tuya-automations
description: Configure MiLumoHomeKit Tuya sensor automations (doorbell/vibration/shock events) that route to ntfy push topics and Alexa TTS broadcasts. Use when editing config/automations.json, routing ntfy notifications to a specific topic (e.g. casa), announcing on all Echo devices ("En todas partes"), finding a Tuya device_id, connecting to the Raspberry Pi (SSH + REST API), or deploying automation/code changes without touching npm.
---

# MiLumo Tuya automations → ntfy + Alexa TTS

How to make a Tuya sensor (e.g. a vibration detector on the doorbell) trigger
an ntfy push to a specific topic AND an Alexa announcement on all Echo devices.

## Data flow

```
Tuya vibration detector (shock_state=vibration)
        │  polling (3s) AND Pulsar push events
        ▼
TuyaEventMonitor (tuya_event_monitor.py) — config: config/automations.json
        │  on value transition INTO the rule's "value"
        ▼
   ntfy action ──► NotificationManager.send() ──► ntfy.sh/<topic>
        │            topic override = rule's ntfy.topic (or global notifications.json topic)
   alexa action ──► AlexaTTSManager.speak() ──► speak.js (alexa-remote2) ──► Echo(s)
```

Both actions run in parallel on a thread pool; one rule can do both.

## The automation config (`config/automations.json`)

The Pi is the source of truth for this file. It is **gitignored** (`config/`)
and **excluded from deploys** (`deploy_to_pi.sh`), so a local copy is just a
working copy. Read/write it through the REST API (reloads live, no restart).

Working doorbell example:

```json
{
  "poll_interval_seconds": 3,
  "automations": [
    {
      "name": "doorbell_vibration",
      "enabled": true,
      "device_id": "eb5cbcff9e4feb5bfcqka5",
      "datapoint": "shock_state",
      "value": "vibration",
      "cooldown_seconds": 15,
      "ntfy": {
        "topic": "casa",
        "server_url": "https://ntfy.sh",
        "title": "Interfon",
        "message": "Tocaron el interfon",
        "priority": "high",
        "tags": ["doorbell", "bell"]
      },
      "alexa": {
        "text": "Tocaron el interfon",
        "device": "En todas partes",
        "language": "es-MX"
      }
    }
  ]
}
```

### Rule fields

| Field | Required | Meaning |
|---|---|---|
| `name` | yes | Unique key used in logs and audit `source` |
| `device_id` | yes | Tuya device ID (see "Finding a device_id") |
| `datapoint` | yes | Tuya datapoint code, e.g. `shock_state` |
| `value` | yes | Value that fires the rule, e.g. `vibration` |
| `cooldown_seconds` | no | Min seconds between triggers (default 15). A doorbell can vibrate many times per ring. |
| `poll_interval_seconds` | no | Top-level; poll cadence (Pi uses 3s) |

### `ntfy` action

| Key | Meaning |
|---|---|
| `message` | **Required** (validated). Notification body. |
| `topic` | **Override** ntfy topic for THIS rule. If omitted, the global `config/notifications.json` topic is used. |
| `server_url` | Override ntfy server (default `https://ntfy.sh`). |
| `title`, `priority`, `tags`, `click_url`, `attach_url` | Standard ntfy fields (JSON API, priority as string `high`/`max`/etc.). |

**Gotcha:** the `topic`/`server_url` overrides require deployed code from
2026-07-31+ (`notification_manager.send()` accepts `topic`/`server_url`). On
older Pi code the rule silently falls back to the global topic. After deploying
new `.py` files a **service restart is required** (Python modules load at
startup).

### `alexa` action

| Key | Meaning |
|---|---|
| `text` | **Required** (validated). Text Alexa speaks. |
| `device` | Echo name from the Amazon account, **exact** (case matters for config hygiene). `"En todas partes"` = the Everywhere group → **broadcasts on all Echos**. |
| `language` | Optional; defaults to `config/alexa_tts.json` (`es-MX`). |

## Global ntfy config (`config/notifications.json`)

```json
{
  "enabled": true,
  "server_url": "https://ntfy.sh",
  "topic": "milumo-cupones-ds",
  "default_priority": "high",
  "default_tags": ["coupon", "rappi"]
}
```

This is the **fallback** topic used by every `NotificationManager.send()` call
that doesn't pass an explicit `topic` (coupons, health alerts, `POST /notify`,
automations without a rule-level `topic`). The doorbell rule routes to `casa`
via its own `topic` override — the global topic stays untouched for everyone
else.

## Finding a Tuya device_id

```bash
# Refresh inventory from Tuya cloud, then read the cached list (no cloud call):
curl -X POST "$MILUMO_URL/tuya/refresh" -H "Authorization: Bearer $MILUMO_MANAGEMENT_TOKEN"
curl -s "$MILUMO_URL/tuya/devices" -H "Authorization: Bearer $MILUMO_MANAGEMENT_TOKEN"
```

Vibration detectors look like a sensor whose datapoint is `shock_state` and
whose value flips to `vibration` when shaken/ringed. Confirm the exact
`device_id` and datapoint code from the inventory.

## Connecting to the Raspberry Pi

### Env vars (in `~/.zshrc`)

```bash
export RASPBERRY_USER=danielsalazar
export RASPBERRY_HOST=raspberrypi.local
export RASPBERRY_PASSWORD=...
```

### SSH quirk

`raspberrypi.local` resolution/known_hosts is flaky from macOS. Reliable recipe
(works from a fresh shell):

```bash
sshpass -p "$RASPBERRY_PASSWORD" ssh -o StrictHostKeyChecking=no \
  -o PreferredAuthentications=password -o PubkeyAuthentication=no \
  "$RASPBERRY_USER@192.168.88.240" "echo OK"
```

Use the LAN IP (`192.168.88.240`) when `.local` fails. `sshpass` is installed
at `/opt/homebrew/bin/sshpass`.

### Paths and service

```bash
# Pi project root
~/MiLumoHomeKit

# Service (this user has passwordless sudo for systemctl)
sudo systemctl status milumohomekit      # active since <timestamp>
sudo systemctl restart milumohomekit     # safe: restarts Python bridge only, no npm

# Live logs
journalctl -u milumohomekit -f
```

**Restart policy:** restarting `milumohomekit` is fine and does NOT touch npm
or node_modules. The only side effect is TTS cold init (~60s on the first
announcement after restart). What is genuinely hard on this Pi is re-installing
npm/Node — never run `npm install`/`npm ci` on the Pi, and never delete
`scripts/alexa-tts/node_modules`. `deploy_to_pi.sh` already excludes
`node_modules` on purpose.

## REST API (no restart needed for config)

All management routes need `Authorization: Bearer $MILUMO_MANAGEMENT_TOKEN`
(from `config/milumo.env` on the Pi, key `MILUMO_MANAGEMENT_TOKEN`). API is at
`http://<pi-lan-ip>:8081`.

| Endpoint | Purpose |
|---|---|
| `GET /automations` | Read live config + monitor status (`rules_loaded`, `running`) |
| `PUT /automations` | Save config **and reload the monitor live** (no service restart) |
| `GET /alexa/say/devices` | List Echo devices + groups known to TTS (validates `device` names) |
| `POST /notify` | ntfy push (automation token works here too) |
| `POST /alexa/say` | Make an Echo speak now (automation token works here too) |

The **automation token** (`MILUMO_AUTOMATION_TOKEN`) is limited to
`POST /notify` and `POST /alexa/say`. Rules defined inside `automations.json`
use the TTS manager directly and don't need any token.

## Editing rules

The `milumo` CLI manages `automations.json` end-to-end (token resolution: env
var → local `config/milumo.env` → Pi over SSH):

```bash
milumo automations get                     # show Pi's rules + monitor status
milumo automations put [FILE]              # validate + upload + reload live
milumo automations pull                    # copy Pi's rules to local
milumo automations diff                    # local vs Pi
milumo validate [--skip-echo]              # also validates automations.json
```

For humans, the full reference lives at `docs/tuya_automations.md`.

Manual API flow (equivalent):

1. `GET /automations` to read the current config + confirm the monitor is running.
2. Build the complete new config object.
3. `PUT /automations` with the new object → file saved + `reload_config()`.
   Reload clears the previous-values baseline, so an already-vibrating sensor
   will NOT re-trigger immediately (intentional).
4. Confirm: `GET /automations` shows the new rule and `rules_loaded` incremented.

Because config reloads live, changing a rule needs **no deploy and no restart**.
Only `.py` code changes need `scp` + restart.

## Deploying Python code changes (safe recipe)

```bash
PI="danielsalazar@192.168.88.240"

# 1. Back up what's on the Pi
sshpass -p "$RASPBERRY_PASSWORD" ssh -o StrictHostKeyChecking=no \
  -o PreferredAuthentications=password -o PubkeyAuthentication=no "$PI" \
  "cd ~/MiLumoHomeKit && cp file.py file.py.bak.\$(date +%Y%m%d_%H%M%S)"

# 2. Copy ONLY the changed files (never run deploy_to_pi.sh for tiny changes)
sshpass -p "$RASPBERRY_PASSWORD" scp -o StrictHostKeyChecking=no \
  -o PreferredAuthentications=password -o PubkeyAuthentication=no \
  notification_manager.py tuya_event_monitor.py "$PI:~/MiLumoHomeKit/"

# 3. Verify checksums match local
sshpass -p "$RASPBERRY_PASSWORD" ssh ... "$PI" "cd ~/MiLumoHomeKit && md5sum file.py"

# 4. Restart the service (needed for .py changes to take effect)
sshpass -p "$RASPBERRY_PASSWORD" ssh ... "$PI" "sudo systemctl restart milumohomekit"
```

Verify the new code loaded by checking the logs for the monitor start:

```bash
journalctl -u milumohomekit --since '2 min ago' --no-pager | grep -iE 'tuya|notification config'
```

## Verification recipes

Test that an ntfy topic route works end-to-end (no doorbell needed):

```bash
# From the Pi (uses deployed code):
sshpass -p "$RASPBERRY_PASSWORD" ssh ... danielsalazar@192.168.88.240 \
  "cd ~/MiLumoHomeKit && /home/danielsalazar/.local/bin/uv run --no-sync python -c \"
from notification_manager import NotificationManager
print(NotificationManager().send('prueba', title='TEST', topic='casa', source='verification'))
\""

# Confirm it landed on the topic (also proves the topic exists):
curl -s "https://ntfy.sh/casa/json?since=10m&poll=1"
```

Test an announcement on all Echos:

```bash
curl -s --max-time 140 -X POST "$MILUMO_URL/alexa/say" \
  -H "Authorization: Bearer $MILUMO_AUTOMATION_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"text":"Tocaron el interfon","device":"En todas partes"}'
```

`GET /alexa/say/devices` returns the current device list — `"En todas partes"`
must be present for broadcast to work.

## Gotchas

- **ntfy per-rule `topic` needs new code + restart.** Config reload doesn't
  reload Python modules.
- **First TTS after service restart/idle takes ~60s** (cold Alexa session);
  later calls ~5s. Don't mistake it for a failure.
- **Do not run npm commands on the Pi.** `scripts/alexa-tts/node_modules` is
  precious.
- **`.local` hostname is flaky from this Mac** — prefer the LAN IP
  `192.168.88.240` with password-only auth.
- **Don't leak secrets.** Never write `RASPBERRY_PASSWORD`, the management
  token, or the Alexa cookie into the skill or any committed file. Tokens live
  in `config/milumo.env` (gitignored).
- Doorbell sensors emit many vibrations per ring; the 15s cooldown prevents
  spam. Lower `cooldown_seconds` only if you want repeats.

## Related docs

- `docs/tuya_automations.md` — human-readable reference (same content).
- `milumo` skill — devices.json, groups, cascading, TTS internals.
- `milumo-admin` skill — credential-free API admin flow.
