# MiLumo Tuya automations skill

This package contains the `milumo-tuya-automations` skill for configuring Tuya
sensor automations (doorbell / vibration / shock events) that push an ntfy
notification to a specific topic (e.g. `casa`) and announce on all Echo devices
via Alexa TTS.

## Install

Copy `SKILL.md` into your LLM client's skills directory:

```bash
cp SKILL.md ~/.claude/skills/milumo-tuya-automations/SKILL.md
```

The skill is credential-free. It references tokens and passwords only through
environment variables and `config/milumo.env` on the Pi; never put real secrets
into the skill.

## Prerequisites / assumptions

- MiLumoHomeKit running on the Raspberry Pi at `~/MiLumoHomeKit`, service
  `milumohomekit`, API on port 8081.
- `sshpass` installed on macOS (`brew install hudochenkov/sshpass/sshpass`).
- `RASPBERRY_USER`, `RASPBERRY_HOST`, `RASPBERRY_PASSWORD` in `~/.zshrc`.
- Pi LAN IP `192.168.88.240` (use it if `.local` resolution fails).

## What it covers

- `config/automations.json` schema (device_id, datapoint, value, cooldown).
- ntfy action with per-rule `topic`/`server_url` overrides vs the global
  `config/notifications.json` topic.
- Alexa TTS broadcast to `"En todas partes"` (all Echo devices).
- Finding a Tuya `device_id` (`GET /tuya/devices`, `POST /tuya/refresh`).
- Managing rules live with the `milumo` CLI: `milumo automations get|put|pull|diff`
  plus `milumo validate` (which also validates automations.json).
- Safe `scp` + restart deployment of Python changes (never npm on the Pi).
- Verification recipes for ntfy routing and Echo announcements.

The related `milumo` skill covers devices.json, groups, cascading, and TTS
internals; `milumo-admin` covers the credential-free API admin flow. The
human-readable reference lives at `docs/tuya_automations.md`.
