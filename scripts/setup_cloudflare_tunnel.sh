#!/usr/bin/env bash

set -euo pipefail

TUNNEL_NAME="${1:-milumo-alexaapi-gic-mx}"
HOSTNAME_TO_ROUTE="${2:-alexaapi.gic.mx}"
LOCAL_SERVICE_URL="${3:-http://localhost:8081}"
CLOUDFLARED_DIR="${HOME}/.cloudflared"

if ! command -v cloudflared >/dev/null 2>&1; then
  echo "cloudflared is not installed." >&2
  exit 1
fi

mkdir -p "${CLOUDFLARED_DIR}"

if [ ! -f "${CLOUDFLARED_DIR}/cert.pem" ]; then
  echo "cloudflared is not authenticated yet. Run: cloudflared tunnel login" >&2
  exit 1
fi

echo "Creating tunnel '${TUNNEL_NAME}'..."
CREATE_OUTPUT="$(cloudflared tunnel create "${TUNNEL_NAME}")"
echo "${CREATE_OUTPUT}"

TUNNEL_ID="$(printf '%s\n' "${CREATE_OUTPUT}" | sed -n 's/.*Created tunnel \(.*\) with id \(.*\)$/\2/p' | tail -n1)"
if [ -z "${TUNNEL_ID}" ]; then
  TUNNEL_ID="$(cloudflared tunnel list --output json | python3 -c 'import json,sys; items=json.load(sys.stdin); print(next((x["id"] for x in items if x["name"]=="'"${TUNNEL_NAME}"'"), ""))')"
fi

if [ -z "${TUNNEL_ID}" ]; then
  echo "Unable to determine tunnel ID." >&2
  exit 1
fi

echo "Routing DNS ${HOSTNAME_TO_ROUTE} -> ${TUNNEL_NAME}"
cloudflared tunnel route dns "${TUNNEL_NAME}" "${HOSTNAME_TO_ROUTE}"

CONFIG_PATH="${CLOUDFLARED_DIR}/config.yml"
cat > "${CONFIG_PATH}" <<EOF
tunnel: ${TUNNEL_ID}
credentials-file: ${CLOUDFLARED_DIR}/${TUNNEL_ID}.json

ingress:
  - hostname: ${HOSTNAME_TO_ROUTE}
    service: ${LOCAL_SERVICE_URL}
  - service: http_status:404
EOF

echo "Wrote ${CONFIG_PATH}"
cat "${CONFIG_PATH}"

sudo cloudflared service install
sudo systemctl enable cloudflared
sudo systemctl restart cloudflared
sleep 2
sudo systemctl status cloudflared --no-pager -l | sed -n '1,80p'

echo
echo "Tunnel is configured for https://${HOSTNAME_TO_ROUTE}"
echo "Verify:"
echo "  curl -I https://${HOSTNAME_TO_ROUTE}/health"
echo "  curl -I https://${HOSTNAME_TO_ROUTE}/oauth/health"
