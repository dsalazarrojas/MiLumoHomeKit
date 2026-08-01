## Bridge Restart & Health Endpoints Overview

Use these REST endpoints to let the macOS/iOS app restart the HomeKit bridge whenever a device is added, edited, or deleted, and to confirm the restart succeeded.

### Base URL

```
http://raspberrypi.local:8081
```

(Adjust host/port if the deployment uses different values.)

Use `raspberrypi.local`, not `raspberry.local`. If the hostname is not
resolvable, substitute the Pi's LAN IP. `GET /health` is public and is the
first connectivity check; protected routes require an administrator or
operator bearer token. Connection refused occurs before authentication and
usually means the service is stopped, the Pi address changed, or the API is
bound only to loopback.

---

### `POST /restart-bridge`

Trigger a systemd restart of the MiLumoHomeKit service.

```http
POST /restart-bridge
Accept: application/json
```

#### Success (202 Accepted)

```json
{
  "success": true,
  "message": "Restart initiated for 'milumohomekit.service'",
  "service": "milumohomekit.service",
  "command": "sudo systemctl restart milumohomekit.service"
}
```

**Important:** The HTTP connection may close during the restart (the underlying service stops and the socket drops). Treat a dropped connection as “restart in progress” rather than failure. Follow up with `/health` to confirm completion.

#### Failure (example)

```json
{
  "success": false,
  "error": "systemctl is not available on this host",
  "service": "milumohomekit.service",
  "command": "sudo systemctl restart milumohomekit.service"
}
```

Status codes:

- `503` – restart not configured/available on this host.
- `504` – restart command timed out.
- `500` – other errors (command failed, unexpected exception).

---

### `GET /health`

The existing health endpoint now includes bridge service status.

#### Sample response

```json
{
  "service": "MiLumoHomeKit REST API",
  "status": "healthy",
  "version": "2.0.0",
  "bridge_service": {
    "available": true,
    "service_unit": "milumohomekit.service",
    "active_state": "active",
    "return_code": 0
  }
}
```

Key field: `bridge_service.active_state`

- `active` / `activating` – service is running (restart finished).
- `deactivating` / `inactive` / `failed` – service stopped or restart failed.
- `unknown` – systemctl could not determine the state (retry or raise error).

---

### Recommended App Flow

When adding a Tuya device, refresh the inventory first with `POST /tuya/refresh`.
After the user maps the new device or switch channel to a named MiLumo device,
restart the bridge and poll `/health` until it is active. Inventory refresh
alone does not create a HomeKit accessory.

#### After add/edit/delete device

1. Call `/restart-bridge`.
2. Immediately show UI indicating the bridge is restarting.
3. Poll `/health` every 2–3 seconds.
4. When `bridge_service.active_state` returns to `active` (or `activating`), dismiss the spinner and show success.
5. If polling exceeds a timeout (e.g. 60 seconds) or returns `inactive/failed`, surface an error prompt with retry option.

#### Manual restart button

1. Trigger `/restart-bridge` on tap.
2. Use the same polling + timeout logic as above.
3. Optional: Show current status by hitting `/health` when presenting the screen (e.g. to display “Bridge running” / “Bridge offline” badges).

#### Error handling tips

- Treat dropped HTTP connections on `/restart-bridge` as “restart in progress,” then fall back to `/health` polling.
- Show actionable errors: “Bridge restart timed out; please check the Raspberry Pi or try again.”
- Log both the request and resulting health status to aid support.

---

### Security considerations

- Front-end should continue to include the existing auth (if any).
- Limit who can reach the REST API (e.g. local network or VPN only).
- Rate-limit restart calls on the client (e.g. disable button while a restart is running) to avoid rapid restart loops.
