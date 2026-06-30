# PRD: Cloudflare Tunnel Alexa Bridge for MiLumoHomeKit

## Goal

Expose the Raspberry Pi bridge through a Cloudflare Tunnel so Alexa can control Philips Hue lights through a hosted Alexa Smart Home endpoint, while preserving the existing Siri HomeKit flow and allowing a later migration of selected Siri-to-Alexa automations away from MP3 playback.

## Current State

- `main.py` starts a combined HomeKit bridge plus a Flask REST API.
- `rest_api_server.py` already exposes:
  - Alexa device management for the Siri-to-Alexa bridge
  - Hue light read/write endpoints
  - status and restart endpoints
- `alexa_device_manager.py` already supports two command backends:
  - local audio files
  - outbound URL webhooks
- `config/devices.json` currently mixes both styles:
  - `Angel` and `Samsung` use local audio files
  - `Macprodaniel` and `MacStudioDaniel` already use URL commands

## What Was Added In Code

- `alexa_smarthome.py`
  - Minimal Alexa Smart Home directive handler for Hue lights.
  - Supports:
    - `Alexa.Authorization.AcceptGrant`
    - `Alexa.Discovery.Discover`
    - `Alexa.PowerController.TurnOn`
    - `Alexa.PowerController.TurnOff`
    - `Alexa.ReportState`
- `rest_api_server.py`
  - New public Alexa routes:
    - `POST /alexa/smarthome`
    - `POST /alexa`
    - `GET /alexa/smarthome/health`
- `scripts/migrate_alexa_commands_to_url.py`
  - Cutover tool that converts selected device commands from MP3 to URL commands.
  - Creates a rollback backup automatically.
- `docs/alexa_url_migration.example.json`
  - Example mapping file for the migration script.

## Target Architecture

1. Siri / HomeKit stays local on the Pi and continues using `hap-python`.
2. Hue stays local on the LAN and is controlled by the Pi through the existing Hue Bridge API.
3. Cloudflare Tunnel exposes only the Flask API endpoint needed for Alexa and optional webhook endpoints.
4. Alexa Smart Home Skill sends directives from Amazon to `https://alexaapi.gic.mx/alexa/smarthome`.
5. The Pi translates Alexa directives into Hue API calls.
6. Existing Siri-to-Alexa commands can remain MP3-based until you explicitly migrate chosen devices to URL commands.

## Requirements

### Functional

- Alexa can discover Hue lights from the Pi bridge.
- Alexa can turn Hue lights on and off.
- Alexa can request current on/off state for Hue lights.
- Existing HomeKit exposure of Hue and Alexa devices must keep working during tunnel rollout.
- Existing MP3 command devices must keep working until a controlled cutover.
- A migration path must exist to switch selected Alexa devices from MP3 playback to URL webhooks.

### Non-Functional

- No inbound port forwarding on the home router.
- Tunnel must survive Pi reboots.
- Cutover from MP3 to URL commands must be reversible.
- Public endpoint should be isolated to the smallest necessary surface.

## External Work Still Required

### 1. Cloudflare

- Use the production hostname `alexaapi.gic.mx`.
- Create the Cloudflare Tunnel on the free tier.
- Route the hostname to the tunnel.
- Install and run `cloudflared` on the Raspberry Pi as a service.

### 2. Alexa Developer Console

- Create a Smart Home skill.
- Configure the endpoint to:
  - `https://alexaapi.gic.mx/alexa/smarthome`
- Configure account linking using the self-hosted OAuth endpoints on the same hostname.

### 3. OAuth Setup

OAuth account linking is now part of the intended deployment:

- Authorization endpoint:
  - `https://alexaapi.gic.mx/oauth/authorize`
- Token endpoint:
  - `https://alexaapi.gic.mx/oauth/token`
- Login page:
  - `https://alexaapi.gic.mx/oauth/login`

The remaining work is operational:

- generate the admin password hash
- choose the Alexa client ID and client secret
- add the redirect allowlist entries for your actual Alexa skill ID
- place the values into `config/milumo.env` on the Pi

### 4. Siri-to-Alexa Improvement Path

For devices still using MP3 playback, you need to pick the webhook provider or target:

- Voice Monkey
- IFTTT
- a custom routine trigger service you host
- existing local HTTP endpoints if the target device already supports them

After that, run `scripts/migrate_alexa_commands_to_url.py` using a mapping file derived from `docs/alexa_url_migration.example.json`.

## Testing Plan

### Phase 1: Local Validation

- Start the bridge locally.
- Verify:
  - `GET /health`
  - `GET /status`
  - `GET /alexa/smarthome/health`
- Confirm discovered endpoints match actual Hue lights.

### Phase 2: Tunnel Validation

- Create the tunnel to the Pi API port.
- From a device outside the home Wi‑Fi, verify:
  - `https://alexaapi.gic.mx/health`
  - `https://alexaapi.gic.mx/alexa/smarthome/health`
  - `https://alexaapi.gic.mx/oauth/health`

### Phase 3: Alexa Validation

- In the Alexa Developer Console, trigger device discovery.
- Confirm the Hue lights appear in Alexa.
- Test:
  - turn on
  - turn off
  - state sync

### Phase 4: Optional Siri-to-Alexa Migration

- Convert one non-critical MP3 device to URL commands first.
- Test the same action from HomeKit.
- If stable, migrate the next devices.

## Risks

- Cloudflare Access cannot sit in front of the Alexa endpoint if it requires an interactive login.
- If the Flask app is exposed broadly, unrelated management endpoints will also be reachable unless you isolate them with a dedicated hostname/path policy.
- Hue discovery names can drift if lights are renamed in the Philips Hue app; Alexa endpoint IDs remain tied to Hue light IDs, which is stable.
- You must use the actual Alexa skill ID in the OAuth redirect allowlist before account linking will succeed.

## Recommended Rollout Order

1. Keep current config unchanged.
2. Deploy the updated code to the Pi.
3. Stand up the tunnel on `alexaapi.gic.mx`.
4. Validate tunnel health endpoints.
5. Configure OAuth account linking and test the Alexa Smart Home skill for Hue.
6. Only after Hue-over-Alexa works, migrate selected Siri-to-Alexa MP3 devices to URL commands with the migration script.

## Decisions Needed From You

- Confirm the final Alexa skill ID so the redirect allowlist can be filled in precisely.
- Which webhook/routine provider to use for replacing MP3-based Alexa triggers
- Which first device should be used for migration testing
