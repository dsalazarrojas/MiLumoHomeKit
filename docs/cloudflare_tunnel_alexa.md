# Cloudflare Tunnel and Alexa Setup

## Recommended Hostname

Use the dedicated subdomain you selected:

- `alexaapi.gic.mx`

That is fully compatible with Cloudflare Tunnel on the free tier.

## Raspberry Pi Service Target

This project already runs the Flask API on the Pi. The deployment scripts currently use port `8081` on the Pi service, while `main.py` defaults to `8080` if run directly.

Before creating the tunnel, confirm which port the live Pi service is actually using.

## Cloudflare Tunnel Example

Example `cloudflared` config:

```yaml
tunnel: <TUNNEL-UUID>
credentials-file: /home/pi/.cloudflared/<TUNNEL-UUID>.json

ingress:
  - hostname: alexaapi.gic.mx
    path: ^/alexa(/|$)
    service: http://localhost:8081
  - hostname: alexaapi.gic.mx
    path: ^/oauth(/|$)
    service: http://localhost:8081
  - hostname: alexaapi.gic.mx
    path: ^/mercadolibre/(callback|notifications)$
    service: http://localhost:8081
  - hostname: alexaapi.gic.mx
    path: ^/tm/[^/]+(/|$)
    service: http://localhost:8081
  - service: http_status:404
```

## Health Checks To Use

Once the tunnel is up, verify:

- `https://alexaapi.gic.mx/health`
- `https://alexaapi.gic.mx/alexa/smarthome/health`
- `https://alexaapi.gic.mx/oauth/health`
- `https://alexaapi.gic.mx/mercadolibre/callback`

`/status` is intentionally LAN-only and requires a management token.

## Alexa Skill Endpoint

Use:

`https://alexaapi.gic.mx/alexa/smarthome`

The code also accepts `POST /alexa`, but `/alexa/smarthome` is the clearer production path.

## What The New Alexa Endpoint Supports

- Hue light discovery
- Hue on/off control
- Hue state reporting

It still does not implement:

- brightness
- color
- scenes
- account-linking token validation
- proactive state change reports

## Safe Cutover For Existing MP3 Devices

To keep the current setup until the last minute:

1. Leave `config/devices.json` unchanged.
2. Bring up the tunnel and validate Alexa Hue control first.
3. Prepare a mapping JSON using [alexa_url_migration.example.json](/Volumes/2tb Mac Pro M2/GitHub/MiLumoHomeKit/docs/alexa_url_migration.example.json).
4. Dry-run the migration:

```bash
python3 scripts/migrate_alexa_commands_to_url.py \
  --config config/devices.json \
  --mapping docs/alexa_url_migration.example.json \
  --dry-run
```

5. Run the real cutover when ready:

```bash
python3 scripts/migrate_alexa_commands_to_url.py \
  --config config/devices.json \
  --mapping docs/alexa_url_migration.example.json
```

The script writes a timestamped rollback backup next to `config/devices.json`.

## OAuth Endpoints For Alexa Account Linking

Configure these in the Alexa Developer Console:

- Authorization URI:
  - `https://alexaapi.gic.mx/oauth/authorize`
- Access Token URI:
  - `https://alexaapi.gic.mx/oauth/token`

The bridge expects credentials in `config/milumo.env` loaded by systemd.

Use [milumo.env.example](/Volumes/2tb%20Mac%20Pro%20M2/GitHub/MiLumoHomeKit/config/milumo.env.example) as the template.

Generate the password hash with:

```bash
python3 scripts/generate_oauth_password_hash.py
```
