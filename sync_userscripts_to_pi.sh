#!/bin/bash
# Copy Tampermonkey .user.js files to the Pi (served by MiLumoHomeKit /tm/ routes).
# Does not restart the service — static files are read on each request.

set -euo pipefail

RASPBERRY_USER="${RASPBERRY_USER:-${PI_USER:-pi}}"
RASPBERRY_HOST="${RASPBERRY_HOST:-${PI_HOST:-raspberrypi.local}}"
RASPBERRY_PASSWORD="${RASPBERRY_PASSWORD:-${PI_PASSWORD:-}}"
REMOTE_DIR="${REMOTE_DIR:-/home/${RASPBERRY_USER}/MiLumoHomeKit/userscripts}"

# Default: sibling repo next to MiLumoHomeKit
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
DEFAULT_SRC="$(cd "${SCRIPT_DIR}/../tampermonkeyDaniel/scripts" 2>/dev/null && pwd || true)"
TAMPERMONKEY_SCRIPTS_DIR="${TAMPERMONKEY_SCRIPTS_DIR:-${DEFAULT_SRC}}"

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

print_status() { echo -e "${BLUE}[UPDATE]${NC} $1"; }
print_success() { echo -e "${GREEN}[SUCCESS]${NC} $1"; }
print_warning() { echo -e "${YELLOW}[WARNING]${NC} $1"; }
print_error() { echo -e "${RED}[ERROR]${NC} $1"; }

if [[ -z "${TAMPERMONKEY_SCRIPTS_DIR}" || ! -d "${TAMPERMONKEY_SCRIPTS_DIR}" ]]; then
    print_error "Source scripts directory not found."
    print_error "Set TAMPERMONKEY_SCRIPTS_DIR to your tampermonkeyDaniel/scripts folder."
    print_error "Tried: ${TAMPERMONKEY_SCRIPTS_DIR:-<empty>}"
    exit 1
fi

count=$(find "${TAMPERMONKEY_SCRIPTS_DIR}" -maxdepth 1 -name '*.user.js' | wc -l | tr -d ' ')
if [[ "${count}" -eq 0 ]]; then
    print_error "No .user.js files in ${TAMPERMONKEY_SCRIPTS_DIR}"
    exit 1
fi

print_status "Source: ${TAMPERMONKEY_SCRIPTS_DIR} (${count} scripts)"
print_status "Target: ${RASPBERRY_USER}@${RASPBERRY_HOST}:${REMOTE_DIR}"

if [[ -n "${RASPBERRY_PASSWORD}" ]]; then
    if ! command -v sshpass >/dev/null 2>&1; then
        print_error "sshpass is required when RASPBERRY_PASSWORD is set"
        exit 1
    fi
    SSH=(sshpass -p "${RASPBERRY_PASSWORD}" ssh -o StrictHostKeyChecking=no)
    RSYNC=(sshpass -p "${RASPBERRY_PASSWORD}" rsync -e "ssh -o StrictHostKeyChecking=no")
else
    SSH=(ssh -o StrictHostKeyChecking=no)
    RSYNC=(rsync -e "ssh -o StrictHostKeyChecking=no")
fi

print_status "Ensuring remote directory exists..."
"${SSH[@]}" "${RASPBERRY_USER}@${RASPBERRY_HOST}" "mkdir -p '${REMOTE_DIR}'"

print_status "Syncing *.user.js (deletes remote scripts removed locally)..."
"${RSYNC[@]}" -avz --delete --include='*/' --include='*.user.js' --exclude='*' \
    "${TAMPERMONKEY_SCRIPTS_DIR}/" \
    "${RASPBERRY_USER}@${RASPBERRY_HOST}:${REMOTE_DIR}/"

print_success "Userscripts synced to Pi"
print_status "They are served immediately (no restart needed) if TM_SCRIPTS_TOKEN is set in milumo.env"
print_status "Import zip: https://alexaapi.gic.mx/tm/<TM_SCRIPTS_TOKEN>/export.zip"
