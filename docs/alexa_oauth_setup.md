# Alexa OAuth Setup

## URLs To Use

For your chosen hostname `alexaapi.gic.mx`:

- Smart Home endpoint:
  - `https://alexaapi.gic.mx/alexa/smarthome`
- Authorization URI:
  - `https://alexaapi.gic.mx/oauth/authorize`
- Access Token URI:
  - `https://alexaapi.gic.mx/oauth/token`
- Login page test:
  - `https://alexaapi.gic.mx/oauth/login`

Mercado Libre OAuth callback:

- `https://alexaapi.gic.mx/mercadolibre/callback`

Mercado Libre notifications callback:

- `https://alexaapi.gic.mx/mercadolibre/notifications`

Register the OAuth callback URI in the Mercado Libre application settings and
set `MILUMO_MERCADOLIBRE_REDIRECT_URI` to that value in the Pi's
`config/milumo.env`. Register the notifications callback URI in the separate
notifications URL field.

## Pi Environment File

Create `config/milumo.env` on the Raspberry Pi from [milumo.env.example](/Volumes/2tb%20Mac%20Pro%20M2/GitHub/MiLumoHomeKit/config/milumo.env.example).

Required values:

- `MILUMO_OAUTH_ISSUER=https://alexaapi.gic.mx`
- `MILUMO_OAUTH_CLIENT_ID`
- `MILUMO_OAUTH_CLIENT_SECRET`
- `MILUMO_OAUTH_USERNAME`
- `MILUMO_OAUTH_PASSWORD_HASH`
- `MILUMO_OAUTH_SESSION_SECRET`
- `MILUMO_OAUTH_REDIRECT_ALLOWLIST`

If you want Alexa routine trigger events for Siri-controlled Alexa devices, also add:

- `MILUMO_ALEXA_EVENT_CLIENT_ID`
- `MILUMO_ALEXA_EVENT_CLIENT_SECRET`
- `MILUMO_ALEXA_EVENT_REGION=na`

## How To Generate The Password Hash

Run:

```bash
python3 scripts/generate_oauth_password_hash.py
```

Paste the output into `MILUMO_OAUTH_PASSWORD_HASH`.

## How To Generate The Session Secret

Use a long random string, for example:

```bash
python3 - <<'PY'
import secrets
print(secrets.token_urlsafe(48))
PY
```

## Alexa Developer Console Settings

Use Authorization Code Grant.

Recommended values:

- Client ID:
  - generate a random value and use the same value in Alexa and `milumo.env`
- Client Secret:
  - generate a random value and use the same value in Alexa and `milumo.env`
- Scope:
  - `smart_home`
- Domain list:
  - `https://alexaapi.gic.mx`

After the skill is created, Alexa will provide your skill ID. Then update:

- `MILUMO_OAUTH_REDIRECT_ALLOWLIST`

with the exact redirect URLs Alexa uses for that skill ID, for example:

- `https://layla.amazon.com/api/skill/link/<your-skill-id>`
- `https://pitangui.amazon.com/api/skill/link/<your-skill-id>`
- `https://alexa.amazon.co.jp/api/skill/link/<your-skill-id>`

## Enable Alexa Event Sending

For Siri -> MiLumo -> Alexa Routine trigger devices, enable the Alexa permission to send events.

In the Alexa Developer Console:

1. Open the skill.
2. Go to `Tools > Permissions`.
3. Enable `Send Alexa Events`.
4. Copy the skill credentials shown there into:
   - `MILUMO_ALEXA_EVENT_CLIENT_ID`
   - `MILUMO_ALEXA_EVENT_CLIENT_SECRET`

These are the credentials MiLumo uses to exchange the `AcceptGrant` code and send `Alexa.SimpleEventSource` events to the Alexa event gateway.

## Trigger Device Config Format

To replace the MP3 path for an Alexa-only device, update `config/devices.json` so the commands use `alexa_trigger`:

```json
{
  "name": "Angel",
  "type": "light",
  "commands": {
    "on": { "type": "alexa_trigger" },
    "off": { "type": "alexa_trigger" }
  }
}
```

Alexa discovery will expose a separate routine-trigger endpoint named `Angel Trigger`, while HomeKit can still keep the user-facing device name `Angel`.

## Validation

After deploying and restarting the service:

- open `https://alexaapi.gic.mx/oauth/health`
- open `https://alexaapi.gic.mx/alexa/smarthome/health`
- verify `oauth.enabled` is `true`
- verify `event_gateway.enabled` is `true`
- verify the login page loads
- re-link the skill so Alexa sends `AcceptGrant`
- confirm `event_gateway.token_available` becomes `true`
- then run Alexa discovery and create routines from the discovered `... Trigger` endpoints

## Important Limitation

This implementation is intentionally single-user. It is correct for a personal self-hosted bridge, but it is not a multi-tenant OAuth service.
