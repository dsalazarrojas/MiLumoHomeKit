# MiLumo Frontend Overview

This document explains the current frontend setup that ships with MiLumoHomeKit, the files involved, and how they interact with the Python backend.

## 1. Deployment Model

- **Single-page UI served by Flask** – the REST API process now serves the control panel directly from `webui/index.html`. No separate Node.js server or build pipeline runs on the Raspberry Pi.
- **Static assets only** – the page is a self-contained HTML file with embedded CSS and vanilla JavaScript. There are no runtime dependencies, bundles, or external CDNs.
- **Auto-discovery** – `rest_api_server.py` looks for assets in:
  1. The directory provided by `MILUMO_FRONTEND_DIR` or `MILUMO_WEBUI_DIR` (optional override).
  2. `webui/` (current production UI).
  3. `frontend/dist/` (legacy Vite build output, kept for reference).

When an `index.html` file is found, the root endpoint (`/`) returns it and disables caching so updates are picked up immediately after deployment.

## 2. Lightweight UI (`webui/`)

| File | Purpose |
|------|---------|
| `webui/index.html` | Minimal single-page control panel. Lists Alexa devices, runs commands, and manages MP3 uploads/deletes via the REST API. Styling is inline and adapts to light/dark schemes. |

### Core features
- Fetches `/alexa-devices`, `/alexa-devices/<device>/command`, `/hue-lights`, `/hue-lights/<light>/state`, `/mp3-files`, and `/upload-mp3`.
- Presents MiLumo (Alexa) devices and Hue lights side-by-side, letting each run commands directly from the browser.
- Stores MiLumo device favorites in the browser's `localStorage` and exposes a "Show Favorites" toggle so each control panel can surface its own shortlist without any server changes.
- Renders Alexa group devices even when they have no dedicated audio commands, showing their member list and cascading "on/off" requests to each member.
- Displays mixed MiLumo/Hue groups with clear labeling; the Pi now cascades `on/off` to Hue members via the Hue bridge just like the native apps.
- Uses plain `fetch()` calls with small helper functions for status, toasts, and optimistic UI feedback.
- No build step: update the HTML file and redeploy.

### Customization tips
- Copy `webui/index.html` and adjust the HTML/CSS/JS directly.
- For heavier changes, you can split the CSS or JS into additional files and reference them from `index.html`.
- If you move the assets somewhere else, set `MILUMO_FRONTEND_DIR=/path/to/ui` in the service environment and restart the service.

## 3. REST API Integration

`rest_api_server.py` hooks:

| Code location | Description |
|---------------|-------------|
| `rest_api_server.py:58` | Determines the frontend directory. |
| `rest_api_server.py:76` | Handles `GET /` and streams `index.html` if available. |
| Existing routes (`/alexa-devices`, `/mp3-files`, etc.) | Consumed directly by the UI via AJAX requests. |

The Flask server is still the authoritative source for device management, media upload, and audio tests; the UI simply invokes the same endpoints that other clients can use.

## 4. Deployment Notes

- `deploy_to_pi.sh` now excludes `frontend/` and any `node_modules` folders when syncing to the Raspberry Pi.
- The Pi should contain only the Python backend, media directory, configuration files, and the lightweight `webui/` assets.
- To force the backend to use a different UI directory, edit `milumohomekit.service` and add `Environment=MILUMO_FRONTEND_DIR=/path/you/want`.
