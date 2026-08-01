#!/usr/bin/env bash
# Pull production config from the Pi, diff against local, and deploy if safe.
# Usage: ./pull_and_diff_config.sh [devices.json|hue_config.json|all]

set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_DIR"

# Config files that are excluded from deploy_to_pi.sh (Pi keeps its own version)
CONFIG_FILES=(
  "config/devices.json"
  "config/hue_bridge.json"
  "config/hue_config.json"
  "config/homekit_state.json"
)

TARGET="${1:-config/devices.json}"

RASPBERRY_USER="${RASPBERRY_USER:-${PI_USER:-pi}}"
RASPBERRY_HOST="${RASPBERRY_HOST:-${PI_HOST:-raspberrypi.local}}"
RASPBERRY_PASSWORD="${RASPBERRY_PASSWORD:-${PI_PASSWORD:-}}"

if [ -z "$RASPBERRY_PASSWORD" ]; then
  SSH_CMD=(ssh -o StrictHostKeyChecking=no)
  SCP_CMD=(scp -o StrictHostKeyChecking=no)
else
  if ! command -v sshpass >/dev/null 2>&1; then
    echo "Error: sshpass is required. Install with: brew install hudochenkov/sshpass/sshpass" >&2
    exit 1
  fi
  SSH_CMD=(sshpass -p "$RASPBERRY_PASSWORD" ssh -o StrictHostKeyChecking=no)
  SCP_CMD=(sshpass -p "$RASPBERRY_PASSWORD" scp -o StrictHostKeyChecking=no)
fi

FILES_TO_PROCESS=()
if [ "$TARGET" = "all" ]; then
  FILES_TO_PROCESS=("${CONFIG_FILES[@]}")
elif [[ " ${CONFIG_FILES[*]} " == *" $TARGET "* ]]; then
  FILES_TO_PROCESS=("$TARGET")
else
  echo "Usage: $0 [${CONFIG_FILES[*]} | all]" >&2
  exit 1
fi

echo "============================================================"
echo "  Pull & Diff Production Config from Raspberry Pi"
echo "  Target: $RASPBERRY_USER@$RASPBERRY_HOST"
echo "============================================================"

# Test connection
echo
echo "[1/3] Testing connection to Pi..."
"${SSH_CMD[@]}" -o ConnectTimeout=10 "$RASPBERRY_USER@$RASPBERRY_HOST" "echo 'OK'" >/dev/null 2>&1 || {
  echo "Error: cannot connect to $RASPBERRY_USER@$RASPBERRY_HOST" >&2
  exit 1
}
echo "  Connected."

BACKUP_DIR="config/backups/$(date +%Y%m%d_%H%M%S)"
mkdir -p "$BACKUP_DIR"

for REL_PATH in "${FILES_TO_PROCESS[@]}"; do
  PI_FILE="$REL_PATH"
  LOCAL_FILE="$REL_PATH"
  LOCAL_BACKUP="$BACKUP_DIR/$(basename "$REL_PATH")"

  echo
  echo "--- $REL_PATH ---"

  # Pull from Pi
  echo "  [2/3] Pulling from Pi..."
  if "${SCP_CMD[@]}" "$RASPBERRY_USER@$RASPBERRY_HOST:~/MiLumoHomeKit/$PI_FILE" "/tmp/pi_$(basename "$REL_PATH")" 2>/dev/null; then
    echo "  Pulled."

    # Backup local
    if [ -f "$LOCAL_FILE" ]; then
      cp "$LOCAL_FILE" "$LOCAL_BACKUP"
      echo "  Local backup: $LOCAL_BACKUP"
    fi

    # Diff
    echo "  [3/3] Diff (local ← → Pi):"
    if diff -u "$LOCAL_FILE" "/tmp/pi_$(basename "$REL_PATH")" 2>/dev/null; then
      echo "  ✓ No differences — local and Pi are in sync."
    else
      echo
      echo "  ⚠ Differences found (shown above)."
      echo
      read -r -p "  Overwrite local with Pi's version? [y/N] " overwrite
      if [[ "$overwrite" =~ ^[Yy]$ ]]; then
        cp "/tmp/pi_$(basename "$REL_PATH")" "$LOCAL_FILE"
        echo "  Local overwritten with Pi's version."
      fi

      read -r -p "  Push local to Pi and restart bridge? [y/N] " push
      if [[ "$push" =~ ^[Yy]$ ]]; then
        "${SCP_CMD[@]}" "$LOCAL_FILE" "$RASPBERRY_USER@$RASPBERRY_HOST:~/MiLumoHomeKit/$PI_FILE"
        "${SSH_CMD[@]}" "$RASPBERRY_USER@$RASPBERRY_HOST" "sudo systemctl restart milumohomekit"
        echo "  Pushed to Pi and bridge restarted."
      fi
    fi

    rm -f "/tmp/pi_$(basename "$REL_PATH")"
  else
    echo "  ⚠ Could not pull from Pi (file may not exist there yet). Skipping."
  fi
done

echo
echo "Done. Backups saved to $BACKUP_DIR"
