---
name: milumo-admin
description: Administer a MiLumoHomeKit Raspberry Pi through its authenticated LAN API. Use for listing, controlling, validating, adding, updating, removing, and grouping Hue/Alexa devices.
---

# MiLumo administration

Use the MiLumo API on the home network. Never ask for or use SSH passwords,
Hue credentials, Alexa cookies, or access to the Raspberry Pi filesystem.

Configure these values locally on the user’s machine:

```text
MILUMO_URL=http://raspberrypi.local:8081
MILUMO_TOKEN=<the token assigned to this user>
```

The canonical hostname is `raspberrypi.local` (not `raspberry.local`) and the
API port is `8081`. If `.local` discovery fails, use the Raspberry Pi's LAN IP
instead, for example `http://192.168.1.42:8081`.

`ERR_CONNECTION_REFUSED` is a connectivity/service problem, not a missing
token. Check `GET /health` without a token. An HTTP `401` from a protected
route proves the API is reachable and only needs credentials. From a local
console or SSH session on the Pi, check:

```bash
sudo systemctl status milumohomekit --no-pager
sudo ss -ltnp | grep ':8081'
sudo journalctl -u milumohomekit -n 80 --no-pager
```

If the service is running but only listens on `127.0.0.1`, set
`MILUMO_API_HOST=0.0.0.0` in `config/milumo.env` and restart the service.

The administrator token has full access. The operator token has only the
permissions chosen by the administrator. Do not copy either token into this
skill, source control, prompts, or shared documentation.

For a fresh three-token setup, run `./create_role_tokens.sh` on the Pi (or on
its local console). It generates an administrator token for user 1, an
operator token for user 2, and a separate automation token for scripts. Save
each printed value immediately; the script does not provide a later read-back
mechanism. Rotating them invalidates the previous values and requires updating
the apps/scripts that use them.

## Token and voice-control boundaries

Use the administrator token for administration only. Use the operator token
for the permissions assigned to that user. Use the separate automation token
only from external event scripts.

An Alexa voice command such as “Alexa, prende Llego Paquete” does not call
`POST /alexa/say`. Alexa calls the public Smart Home webhook
`POST /alexa/smarthome`, and MiLumo then invokes its internal `alexa_say`
handler. The Alexa OAuth/event credentials remain on the Pi and must never be
placed in this skill.

## Safe workflow

1. `GET /management/access` to confirm the role.
2. `GET /alexa-devices` and `GET /hue-lights` to build current context.
3. Use `POST /tuya/refresh` or the site's **Refresh Tuya Devices** button to
   refresh the Tuya inventory after pairing a new device. Use `GET
   /tuya/devices` to read the last cached inventory without calling Tuya.
4. For a configuration change, construct a complete proposed device object.
5. Show the proposed change and ask for confirmation.
6. Apply it with `POST /alexa-devices` or `PUT /alexa-devices/{name}`.
7. If the API returns HTTP 422, show every `validation_errors` entry and revise.

All configuration validation is performed by MiLumo itself. The model must
not invent command types or bypass validation by writing files directly.

Supported device types are `light`, `switch`, `tv`, `fan`, `outlet`, and
`group`. Supported command types are MP3 filename strings, `url`,
`alexa_trigger`, `alexa_say`, `vlc`, and `shutdown_scheduler`.

Tuya datapoint devices use `tuya_device_id` and, when needed, a
`tuya_switch_code` such as `switch_1`. Set `alexa_exclude: true` for these
MiLumo definitions so HomeKit/Siri uses the direct Tuya path while Alexa uses
the native Tuya device. This flag suppresses only the duplicate normal MiLumo
endpoint; an excluded device with `alexa_trigger` commands still publishes its
trigger endpoint for Alexa routines.

Tuya IR devices additionally use `tuya_ir_remote_id` and
`tuya_ir_category_id`, plus `tuya_ir_key_on`/`tuya_ir_key_off` for standard
keys. Use `tuya_ir_raw: true` with `tuya_ir_key_id_on`/`tuya_ir_key_id_off`
for learned keys. Obtain these IDs and keys from Tuya rather than guessing.
Many televisions expose only one toggle `Power` key (`duplicate_power: true`),
so MiLumo cannot know the physical TV state after a restart. Treat Siri on/off
as a toggle for those IR devices unless the Tuya remote metadata provides
separate power-on and power-off keys.

Refreshing Tuya inventory does not automatically publish new Siri devices.
That is intentional: a multi-gang switch needs a channel mapping and an IR
hub needs remote metadata. After refresh, use the returned device ID and add a
named MiLumo device with `tuya_device_id`, `tuya_switch_code` or IR fields,
and usually `alexa_exclude: true` so Alexa keeps using its native Tuya copy.

Alexa speech uses `POST /alexa/say` with `{ "text": "...", "device": "..." }`.
The `/notify` endpoint is different: it publishes an ntfy notification and
does not make an Echo speak.

## Event automation token

Scripts that call the HTTP endpoints use the separate automation token. Send
it as an HTTP bearer token; never put the literal token in this skill or in a
device definition:

```bash
export MILUMO_AUTOMATION_TOKEN='paste-the-token-locally'

curl -X POST "$MILUMO_URL/notify" \
  -H "Authorization: Bearer $MILUMO_AUTOMATION_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"title":"MiLumo","message":"Package arrived"}'

curl -X POST "$MILUMO_URL/alexa/say" \
  -H "Authorization: Bearer $MILUMO_AUTOMATION_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"text":"Package arrived","device":"En todas partes"}'
```

The automation token is accepted only by `POST /notify` and `POST
/alexa/say`. It cannot administer devices or change configuration.

MiLumo devices configured with `type: alexa_say` use the local TTS manager
directly and do not need this token. Only external programs making HTTP calls
need the `Authorization` header.

Use `POST /alexa-devices/{name}/command` only after showing the user the exact
device and command that will be executed.
