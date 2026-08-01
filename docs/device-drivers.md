# Device drivers and secure deployment

MiLumo publishes a configured device to both HomeKit and the custom Alexa
Smart Home skill. `on` and `off` are the portable voice-assistant contract.

## VLC

Enable VLC's HTTP interface on the machine running VLC, use a password, and
allow it only from the Pi. Configure the same driver object for both commands:

```json
{
  "name": "VLC Playback",
  "type": "switch",
  "commands": {
    "on":  {"type": "vlc", "url": "http://vlc-host:8080", "password": "replace-me"},
    "off": {"type": "vlc", "url": "http://vlc-host:8080", "password": "replace-me"}
  }
}
```

`on` maps to VLC's idempotent resume command and `off` to its idempotent
pause command. MiLumo reads VLC status for state reports.

## Default Browser remote channels

Default Browser can expose its tab shortcuts as channels on a MiLumo `tv`
device. In Default Browser, open **Remote Control...**, enable the service,
and copy the displayed URL and token. The service is disabled by default and
must remain reachable only on the trusted LAN.

In MiLumo's admin page, use **Default Browser Channels** and either:

1. Paste the connection JSON copied from Default Browser
   (`{"base_url":"http://host:8090","token":"…"}`) into the paste field — it
   fills the URL and token for you — or
2. Enter the URL and remote-control token in the separate fields.

Then select an existing device whose type is `tv` and choose **Import
Channels**. MiLumo reads the shortcut configuration from Default Browser and
stores the resulting channel URLs and bearer header in `config/devices.json`.
This keeps the channel definition in Default Browser while making the MiLumo
TV definition quick to reproduce on another bridge or computer.

The generated channel names are suitable for Alexa speech. A shortcut can set
an explicit **Alexa Channel Name**; otherwise its shortcut name is used with
hyphens and underscores converted to spaces. For example:

```json
{
  "name": "Mac Pro",
  "type": "tv",
  "commands": {
    "on": {"type": "url", "url": "http://mac-pro:8082/on"},
    "off": {"type": "shutdown_scheduler", "default_url": "http://mac-pro:8082/off", "token": "replace-me"}
  },
  "channels": {
    "1": {
      "type": "url",
      "name": "YouTube Brave",
      "url": "http://mac-pro:8090/remote/channel/shortcut-id",
      "headers": {"Authorization": "Bearer replace-me"}
    }
  }
}
```

After importing or changing channels, rediscover devices in Alexa. Example
commands are “Alexa, change Mac Pro to YouTube Brave” and “Alexa, next channel
on Mac Pro”. The existing ShutdownScheduler power commands remain independent
of channel switching.

## ShutdownScheduler

Enable ShutdownScheduler's HTTP server and copy its **MiLumo API Token** from
Settings. Its stable local contract is: `POST /off` runs the selected default
action, `POST /on` cancels an active operation, and `GET /status` reports the
current operation. Do not expose this server to the internet. MiLumo leaves
`on` as a safe no-op unless `wake_url` is deliberately configured.

```json
{
  "name": "Mac Studio Power",
  "type": "switch",
  "commands": {
    "on":  {"type": "shutdown_scheduler", "default_url": "http://mac-studio:8082/off", "token": "copy-the-token-from-ShutdownScheduler"},
    "off": {"type": "shutdown_scheduler", "default_url": "http://mac-studio:8082/off", "token": "copy-the-token-from-ShutdownScheduler"}
  }
}
```

## Network boundary

MiLumo now binds its REST API to `127.0.0.1` by default. Set
`MILUMO_MANAGEMENT_TOKEN` and send it as `Authorization: Bearer <token>` for
the management UI/API. `/alexa/*`, `/oauth/*`, and `/health` remain public for
the Alexa service. Configure Cloudflare to publish only `/alexa/*` and
`/oauth/*`; do not publish the management UI, files, restart, device, or
yt-dlp endpoints.

## Operations dashboard

Authenticated clients can call `GET /diagnostics` to verify token setup, Hue
availability, and each configured driver. `GET /audit-log` returns the recent
management command history. The iOS/macOS app exposes this as **Setup Check**
in Settings → MiLumo API Server.
