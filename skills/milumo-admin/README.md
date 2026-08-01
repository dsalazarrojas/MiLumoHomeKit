# MiLumo administration skill

This package contains the credential-free `milumo-admin` skill. Install or
copy the `SKILL.md` file into the skills directory of the LLM client.

Each user must configure their own local API URL and token. The administrator
generates the operator token from the MiLumo homepage using **Generate
Operator Token**. Tokens are secrets and must not be committed to GitHub.

The API is intended for the home LAN. The Alexa Cloudflare tunnel should not
expose the management endpoints or this package as an administration channel.

Troubleshooting: use `raspberrypi.local:8081`; `raspberry.local` is not the
configured hostname. If the hostname does not resolve, use the Pi's LAN IP.
If the browser reports connection refused, check the `milumohomekit` systemd
service and its `8081` listener before troubleshooting tokens. For a fresh
administrator/operator/automation token set, run `./create_role_tokens.sh` on
the Pi and store the three values separately.

For event scripts, use the separate automation token as follows:

```http
Authorization: Bearer <MILUMO_AUTOMATION_TOKEN>
Content-Type: application/json
```

That token is valid only for `POST /notify` and `POST /alexa/say`. MiLumo
devices using the internal `alexa_say` command do not need an HTTP token.

Voice commands from Alexa use the separate `/alexa/smarthome` webhook and
internal MiLumo dispatch. The administration skill must not attempt to
replace that flow with an HTTP call or ask for Alexa OAuth credentials.
