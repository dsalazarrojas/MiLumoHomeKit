#!/bin/bash

# Hue Bridge Auto-Recovery Script
# Finds the Philips Hue bridge after network changes (power outage, DHCP change)
# and updates the service config, then restarts the service.
#
# Usage: ./scripts/hue_bridge_recovery.sh
# Can also be run as a cron job or systemd timer for automatic recovery.

set -euo pipefail

CONFIG_DIR="$HOME/MiLumoHomeKit/config"
HUE_CONFIG="$CONFIG_DIR/hue_config.json"
SERVICE_NAME="milumohomekit"
LOG_FILE="/tmp/hue_recovery.log"

log() { echo "$(date '+%Y-%m-%d %H:%M:%S') - $1" | tee -a "$LOG_FILE"; }
log_info() { log "$1" >&2; }  # log to stderr for use inside functions that return via stdout

# --- Load saved config ---
if [ ! -f "$HUE_CONFIG" ]; then
  log "ERROR: Hue config not found at $HUE_CONFIG"
  exit 1
fi

BRIDGE_IP=$(python3 -c "import json; print(json.load(open('$HUE_CONFIG')).get('bridge_ip', ''))" 2>/dev/null || true)
USERNAME=$(python3 -c "import json; print(json.load(open('$HUE_CONFIG')).get('username', ''))" 2>/dev/null || true)

if [ -z "$USERNAME" ]; then
  log "ERROR: No Hue API key (username) in config. Cannot proceed."
  exit 1
fi

log "Saved config: bridge_ip=$BRIDGE_IP, username=...${USERNAME: -8}"

# --- Function: test if a Hue API key works on a given IP ---
test_bridge() {
  local ip="$1"
  local result
  result=$(curl -s --connect-timeout 3 --max-time 5 "http://$ip/api/$USERNAME/config" 2>/dev/null || true)
  if echo "$result" | python3 -c "
import sys, json
try:
    d = json.load(sys.stdin)
    if 'name' in d and 'bridgeid' in d:
        print(f\"bridgeid={d['bridgeid']},name={d['name']}\")
    else:
        sys.exit(1)
except: sys.exit(1)
" 2>/dev/null; then
    return 0
  fi
  return 1
}

# --- Function: scan a subnet for Hue bridges ---
scan_subnet() {
  local subnet="$1"
  log_info "Scanning subnet $subnet.0/24 for Hue bridges..."
  
  for ip in $(seq 1 254); do
    local test_ip="$subnet.$ip"
    timeout 0.3 bash -c "echo > /dev/tcp/$test_ip/80" 2>/dev/null || continue
    if test_bridge "$test_ip" >&2; then
      log_info "Hue bridge FOUND at $test_ip"
      echo "$test_ip"
      return 0
    fi
  done
  return 1
}

# --- Step 1: Try saved IP ---
FOUND_IP=""
if [ -n "$BRIDGE_IP" ]; then
  log "Step 1: Testing saved bridge IP $BRIDGE_IP..."
  if test_bridge "$BRIDGE_IP"; then
    log "Saved IP $BRIDGE_IP is working. No change needed."
    exit 0
  fi
  log "Saved IP $BRIDGE_IP not reachable (or API key rejected)."
fi

# --- Step 2: Cloud discovery ---
log "Step 2: Trying cloud discovery (discovery.meethue.com)..."
CLOUD_RESULT=$(curl -s --connect-timeout 10 --max-time 15 "https://discovery.meethue.com/" 2>/dev/null || true)
CLOUD_IP=$(echo "$CLOUD_RESULT" | python3 -c "
import sys, json
try:
    data = json.load(sys.stdin)
    if data and len(data) > 0:
        print(data[0].get('internalipaddress', ''))
except: pass
" 2>/dev/null || true)
CLOUD_IP="${CLOUD_IP%%[[:space:]]*}"  # trim whitespace

if [ -n "$CLOUD_IP" ]; then
  log "Cloud discovery returned IP: $CLOUD_IP"
  if test_bridge "$CLOUD_IP"; then
    log "Cloud IP $CLOUD_IP works with saved API key!"
    FOUND_IP="$CLOUD_IP"
  else
    log "Cloud IP $CLOUD_IP found but API key rejected"
  fi
fi

# --- Step 3: Local network scan ---
if [ -z "$FOUND_IP" ]; then
  log "Step 3: Scanning local network..."
  
  # Detect our subnet
  MY_IP=$(ip -4 addr show | grep -oP 'inet \K[0-9.]+(?=/)' | grep -v '127.0.0.1' | head -1 || true)
  
  if [ -n "$MY_IP" ]; then
    SUBNET=$(echo "$MY_IP" | sed 's/\.[0-9]*$//')
    log "Our IP: $MY_IP, scanning subnet: $SUBNET"
    FOUND_IP=$(scan_subnet "$SUBNET" || true)
  fi
  
  # Also try common subnets in case of major network change
  if [ -z "$FOUND_IP" ]; then
    for try_subnet in "192.168.88" "192.168.1" "192.168.0" "10.0.0"; do
      [ "$try_subnet" = "$SUBNET" ] && continue
      FOUND_IP=$(scan_subnet "$try_subnet" 2>/dev/null || true)
      [ -n "$FOUND_IP" ] && break
    done
  fi
fi

# --- Step 4: Update config and restart ---
if [ -n "$FOUND_IP" ]; then
  log "=== WORKING HUE BRIDGE FOUND AT $FOUND_IP ==="
  
  # Update config
  python3 -c "
import json
with open('$HUE_CONFIG') as f:
    cfg = json.load(f)
cfg['bridge_ip'] = '$FOUND_IP'.strip()
with open('$HUE_CONFIG', 'w') as f:
    json.dump(cfg, f, indent=2)
print('Config updated: bridge_ip=' + cfg['bridge_ip'])
"
  
  log "Restarting $SERVICE_NAME service..."
  sudo systemctl restart "$SERVICE_NAME" || {
    log "WARNING: Failed to restart service. Try: sudo systemctl restart $SERVICE_NAME"
  }
  
  sleep 3
  if sudo systemctl is-active --quiet "$SERVICE_NAME"; then
    log "SUCCESS: Service is running with Hue bridge at $FOUND_IP"
    log "Recent logs:"
    journalctl -u "$SERVICE_NAME" --no-pager -n 5 2>/dev/null || true
    exit 0
  else
    log "WARNING: Service failed to restart. Check with: sudo systemctl status $SERVICE_NAME"
    exit 1
  fi
fi

# --- No bridge found ---
log "========================================="
log "CRITICAL: No working Hue bridge found!"
log "Possible causes:"
log "  1. Hue bridge is powered off or crashed (try unplug/replug)"
log "  2. Hue bridge's API key was reset (press link button and re-pair)"
log "  3. Network is completely different"
log ""
log "Manual recovery options:"
log "  a) Check Hue bridge IP from router's DHCP leases"
log "  b) Update config: nano $HUE_CONFIG"
log "  c) Restart service: sudo systemctl restart $SERVICE_NAME"
log "========================================="
exit 1
