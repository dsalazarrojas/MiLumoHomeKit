# Tuya sensor automations → ntfy + Alexa TTS

How MiLumoHomeKit turns a Tuya sensor event (e.g. a doorbell vibration
detector) into an **ntfy push on a specific topic** and an **Alexa
announcement on all Echo devices**.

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

The two actions run in parallel; one rule can do both. The rule fires only on a
transition into the configured `value` (a `none → vibration` edge), never on
startup when the sensor is already showing the value.

## Configuration: `config/automations.json`

The Pi is the **source of truth** for this file. It is gitignored (`config/`)
and excluded from deploys, so a local copy is just a working copy. Manage it
with the `milumo automations` CLI commands (below) or the REST API.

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
| `name` | yes | Unique rule key (used in logs / audit source) |
| `device_id` | yes | Tuya device ID (see below) |
| `datapoint` | yes | Tuya datapoint code, e.g. `shock_state` |
| `value` | yes | Value that fires the rule, e.g. `vibration` |
| `cooldown_seconds` | no | Min seconds between triggers (default 15) — a doorbell vibrates many times per ring |
| `poll_interval_seconds` | no | Top-level; poll cadence (3s in this setup) |

### `ntfy` action

| Key | Meaning |
|---|---|
| `message` | **Required** (validated). Body of the push. |
| `topic` | **Per-rule override.** If omitted, the global `config/notifications.json` topic is used. |
| `server_url` | Per-rule ntfy server override (default `https://ntfy.sh`). |
| `title`, `priority`, `tags`, `click_url`, `attach_url` | Standard ntfy fields. |

**Important:** the `topic`/`server_url` overrides need the code deployed on
2026-07-31+ (`notification_manager.send()` accepts them). Older code silently
falls back to the global topic. After deploying new `.py` files, restart the
service — Python modules load at startup. Rule *config* reloads live; only
Python code changes need the restart.

### `alexa` action

| Key | Meaning |
|---|---|
| `text` | **Required** (validated). Text Alexa speaks. |
| `device` | Echo name from the Amazon account (exact). `"En todas partes"` = the Everywhere group → **broadcasts on all Echo devices**. |
| `language` | Optional; defaults to `es-MX`. |

## Global ntfy config: `config/notifications.json`

```json
{
  "enabled": true,
  "server_url": "https://ntfy.sh",
  "topic": "milumo-cupones-ds",
  "default_priority": "high",
  "default_tags": ["coupon", "rappi"]
}
```

This is the **fallback** topic for every `NotificationManager.send()` call
that doesn't pass an explicit `topic` (coupons, health alerts, `POST /notify`,
automations without a rule-level `topic`). The doorbell rule routes to `casa`
through its own override; the global topic stays untouched for everything else.

## Finding a Tuya device_id

```bash
# Refresh inventory from Tuya cloud, then read the cached list (no cloud call):
curl -X POST "$MILUMO_URL/tuya/refresh" -H "Authorization: Bearer $MILUMO_MANAGEMENT_TOKEN"
curl -s "$MILUMO_URL/tuya/devices"      -H "Authorization: Bearer $MILUMO_MANAGEMENT_TOKEN"
```

Vibration detectors expose a `shock_state` datapoint that flips to
`vibration` when shaken/ringed. Confirm the exact `device_id` and datapoint
code from the inventory before writing the rule.

## Managing rules with the `milumo` CLI

`milumo` (in the repo root) manages `automations.json` and needs no extra
dependencies. It finds the management token via `MILUMO_MANAGEMENT_TOKEN`,
then `config/milumo.env`, then the Pi over SSH.

```bash
# Show the Pi's rules + monitor status (management API)
milumo automations get

# Upload a local file, validate it, reload rules live (no restart)
milumo automations put [FILE]            # default: config/automations.json
milumo -y automations put                # skip the confirmation prompt

# Copy the Pi's version to local (Pi is the source of truth)
milumo automations pull

# Diff local vs Pi
milumo automations diff
```

`milumo validate` (and `milumo validate --skip-echo` offline) now also checks
`config/automations.json`: required fields, `ntfy.message`, `alexa.text`, the
`ntfy.topic` field, and — when Echo names can be fetched — the `alexa.device`
targets against the live Amazon list (so `"En todas partes"` is validated and
typos are caught).

## REST API (no restart needed for config)

Management routes need `Authorization: Bearer $MILUMO_MANAGEMENT_TOKEN`.
The API lives at `http://<pi>:8081`.

| Endpoint | Purpose |
|---|---|
| `GET /automations` | Read live config + monitor status (`rules_loaded`, `running`) |
| `PUT /automations` | Save config **and reload the monitor live** |
| `GET /alexa/say/devices` | List Echo devices/groups known to TTS |
| `POST /notify` | ntfy push (automation token works here) |
| `POST /alexa/say` | Make an Echo speak now (automation token works here) |

Rules defined inside `automations.json` use the TTS manager directly and need
no token. `PUT /automations` clears the previous-value baseline, so a sensor
that is already vibrating won't re-trigger right after a reload.

## Deploying Python code changes safely

```bash
PI="danielsalazar@192.168.88.240"

# 1. Back up what's on the Pi
sshpass -p "$RASPBERRY_PASSWORD" ssh -o StrictHostKeyChecking=no \
  -o PreferredAuthentications=password -o PubkeyAuthentication=no "$PI" \
  "cd ~/MiLumoHomeKit && cp file.py file.py.bak.\$(date +%Y%m%d_%H%M%S)"

# 2. Copy ONLY the changed files (scp; do not run deploy_to_pi.sh for tiny changes)
sshpass -p "$RASPBERRY_PASSWORD" scp -o StrictHostKeyChecking=no \
  -o PreferredAuthentications=password -o PubkeyAuthentication=no \
  notification_manager.py tuya_event_monitor.py "$PI:~/MiLumoHomeKit/"

# 3. Verify checksums match local
md5 notification_manager.py
sshpass -p "$RASPBERRY_PASSWORD" ssh ... "$PI" "cd ~/MiLumoHomeKit && md5sum notification_manager.py"

# 4. Restart the bridge so the new Python code loads
sshpass -p "$RASPBERRY_PASSWORD" ssh ... "$PI" "sudo systemctl restart milumohomekit"
```

### SSH details

- `raspberrypi.local` is flaky from this Mac; use the LAN IP
  `192.168.88.240` with password-only auth:
  `sshpass -p "$RASPBERRY_PASSWORD" ssh -o StrictHostKeyChecking=no -o PreferredAuthentications=password -o PubkeyAuthentication=no "$RASPBERRY_USER@192.168.88.240"`.
- Project root on the Pi: `~/MiLumoHomeKit`. Service: `milumohomekit`.
- Restarting `milumohomekit` is safe and does **not** touch npm/Node. The only
  side effect is a ~60s cold TTS session on the first announcement after
  restart.
- **Never run `npm install`/`npm ci` on the Pi** — `scripts/alexa-tts/node_modules`
  is very hard to restore. `deploy_to_pi.sh` already excludes it.

## Verification

Test the ntfy route end-to-end (no doorbell needed):

```bash
# From the Pi (uses the deployed code):
sshpass -p "$RASPBERRY_PASSWORD" ssh ... danielsalazar@192.168.88.240 \
  "cd ~/MiLumoHomeKit && /home/danielsalazar/.local/bin/uv run --no-sync python -c \"
from notification_manager import NotificationManager
print(NotificationManager().send('prueba', title='TEST', topic='casa', source='verification'))
\""

# Confirm it landed (also proves the topic exists):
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
must be present for the broadcast to work.

## Troubleshooting

- **Push never arrives on `casa`:** the Pi is still running old
  `notification_manager.py`. Deploy the file and restart the service.
- **First TTS after restart/idle takes ~60s:** expected (cold Alexa session);
  later calls are ~5s. Don't mistake it for a failure.
- **`.local` hostname fails:** use the LAN IP with password-only auth (above).
- **`rules_loaded` is 0:** the monitor didn't start — check
  `journalctl -u milumohomekit` for "Tuya event monitor started" and that the
  file has at least one `enabled` rule.
