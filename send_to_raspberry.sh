#!/usr/bin/env bash
# Run from a development Mac to deploy the current MiLumoHomeKit code safely.

set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_DIR"

echo "============================================================"
echo "       Send MiLumoHomeKit update to Raspberry Pi"
echo "============================================================"
echo
echo "This uses deploy_to_pi.sh and preserves the Pi's private config:"
echo "  - config/milumo.env (management/Alexa/OAuth secrets)"
echo "  - device, Hue, HomeKit, and media configuration"
echo
echo "Target: ${RASPBERRY_USER:-${PI_USER:-pi}}@${RASPBERRY_HOST:-${PI_HOST:-raspberrypi.local}}"
echo
read -r -p "Send the current code update to the Raspberry Pi? [y/N]: " response
if [[ ! "$response" =~ ^[Yy]$ ]]; then
    echo "No files were sent."
    exit 0
fi

echo
echo "Starting the existing deployment workflow..."
exec ./deploy_to_pi.sh
