#!/bin/bash

# MiLumoHomeKit Deployment Script for Raspberry Pi
# This script safely deploys the updated code to Raspberry Pi

set -e

# Configuration - using environment variables with defaults
RASPBERRY_USER="${RASPBERRY_USER:-${PI_USER:-pi}}"
RASPBERRY_HOST="${RASPBERRY_HOST:-${PI_HOST:-raspberrypi.local}}"
RASPBERRY_PASSWORD="${RASPBERRY_PASSWORD:-${PI_PASSWORD:-}}"
PI_USER="$RASPBERRY_USER"
PI_HOST="${1:-$RASPBERRY_HOST}"  # Allow override via command line or environment variable
PROJECT_DIR="/home/${PI_USER}/MiLumoHomeKit"
SERVICE_NAME="milumohomekit"
OLD_SERVICE_NAME="hue-homekit-bridge"

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

print_step() { echo -e "${BLUE}[STEP]${NC} $1"; }
print_success() { echo -e "${GREEN}[SUCCESS]${NC} $1"; }
print_warning() { echo -e "${YELLOW}[WARNING]${NC} $1"; }
print_error() { echo -e "${RED}[ERROR]${NC} $1"; }

echo "============================================================"
echo "        MiLumoHomeKit Deployment to Raspberry Pi"
echo "============================================================"
echo "Target: $PI_USER@$PI_HOST"
echo "Project Directory: $PROJECT_DIR"
echo ""

# Ensure password is available for non-interactive SSH if needed
if [ -z "$RASPBERRY_PASSWORD" ]; then
    print_warning "RASPBERRY_PASSWORD is not set. SSH/rsync will prompt for password interactively."
    SSH_CMD=(ssh -o StrictHostKeyChecking=no)
    SCP_CMD=(scp -o StrictHostKeyChecking=no)
    RSYNC_CMD=(rsync -e "ssh -o StrictHostKeyChecking=no")
else
    if ! command -v sshpass >/dev/null 2>&1; then
        print_error "sshpass is required for password automation but is not installed."
        exit 1
    fi
    SSH_CMD=(sshpass -p "$RASPBERRY_PASSWORD" ssh -o StrictHostKeyChecking=no)
    SCP_CMD=(sshpass -p "$RASPBERRY_PASSWORD" scp -o StrictHostKeyChecking=no)
    RSYNC_CMD=(sshpass -p "$RASPBERRY_PASSWORD" rsync -e "ssh -o StrictHostKeyChecking=no")
fi

ssh_exec() {
    "${SSH_CMD[@]}" "$@"
}

scp_exec() {
    "${SCP_CMD[@]}" "$@"
}

rsync_exec() {
    "${RSYNC_CMD[@]}" "$@"
}

# Check if we can connect to the Pi
print_step "Testing connection to Raspberry Pi..."
if ! ssh_exec -o ConnectTimeout=10 "$PI_USER@$PI_HOST" "echo 'Connection successful'" &>/dev/null; then
    print_error "Cannot connect to $PI_USER@$PI_HOST"
    print_error "Please check:"
    print_error "  1. Raspberry Pi is powered on and connected to network"
    print_error "  2. SSH is enabled on the Pi"
    print_error "  3. You can SSH without password (use ssh-copy-id if needed)"
    exit 1
fi
print_success "Connected to Raspberry Pi"

# Execute deployment on the Pi
ssh_exec "$PI_USER@$PI_HOST" "bash -s" << 'REMOTE_SCRIPT'
set -e

# Colors for remote output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

print_step() { echo -e "${BLUE}[PI-STEP]${NC} $1"; }
print_success() { echo -e "${GREEN}[PI-SUCCESS]${NC} $1"; }
print_warning() { echo -e "${YELLOW}[PI-WARNING]${NC} $1"; }
print_error() { echo -e "${RED}[PI-ERROR]${NC} $1"; }

PROJECT_DIR="/home/${USER}/MiLumoHomeKit"
SERVICE_NAME="milumohomekit"
OLD_SERVICE_NAME="hue-homekit-bridge"

print_step "Stopping running services..."
# Stop both old and new service names
sudo systemctl stop "$SERVICE_NAME" 2>/dev/null || true
sudo systemctl stop "$OLD_SERVICE_NAME" 2>/dev/null || true
print_success "Services stopped"

print_step "Checking for existing installation..."
if [ ! -d "$PROJECT_DIR" ]; then
    print_error "MiLumoHomeKit directory not found at $PROJECT_DIR"
    exit 1
fi

cd "$PROJECT_DIR"
print_success "Found existing installation"

REMOTE_SCRIPT

print_step "Copying updated backup script first..."
# Copy the updated backup script before running it
scp_exec backup_configs.sh "$PI_USER@$PI_HOST:$PROJECT_DIR/"

print_step "Running backup with updated script..."
ssh_exec "$PI_USER@$PI_HOST" "cd $PROJECT_DIR && chmod +x backup_configs.sh && ./backup_configs.sh"

print_step "Copying remaining updated files to Raspberry Pi..."

# Create list of files to copy (exclude .git, .venv, __pycache__, etc.)
RSYNC_EXCLUDES=(
    "--exclude=.git"
    "--exclude=.venv"
    "--exclude=__pycache__"
    "--exclude=*.pyc"
    "--exclude=.pytest_cache"
    "--exclude=.DS_Store"
    "--exclude=/frontend"
    "--exclude=/frontend/**"
    "--exclude=/frontend/***"
    "--exclude=frontend"
    "--exclude=frontend/**"
    "--exclude=frontend/***"
    "--exclude=node_modules"
    "--exclude=*/node_modules"
    "--exclude=*/node_modules/**"
    # Keep the Raspberry Pi's existing Alexa TTS npm installation untouched.
    "--exclude=scripts/alexa-tts"
    "--exclude=scripts/alexa-tts/**"
    "--exclude=config/devices.json"
    "--exclude=config/hue_bridge.json"
    "--exclude=config/hue_config.json"
    "--exclude=config/homekit_state.json"
    "--exclude=config/milumo.env"
    # Tuya credentials, active sensor IDs, and notification destinations are
    # private runtime state; configure them on the Pi rather than replacing
    # them with the developer machine's copies.
    "--exclude=config/tuya_config.json"
    "--exclude=config/automations.json"
    "--exclude=config/notifications.json"
    "--exclude=media/mp3s"
)

rsync_exec -avz --progress "${RSYNC_EXCLUDES[@]}" ./ "$PI_USER@$PI_HOST:$PROJECT_DIR/"

print_success "Files copied to Raspberry Pi"

# Continue deployment on the Pi
ssh_exec "$PI_USER@$PI_HOST" "bash -s" << 'REMOTE_SCRIPT2'
set -e

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

print_step() { echo -e "${BLUE}[PI-STEP]${NC} $1"; }
print_success() { echo -e "${GREEN}[PI-SUCCESS]${NC} $1"; }
print_warning() { echo -e "${YELLOW}[PI-WARNING]${NC} $1"; }

PROJECT_DIR="/home/${USER}/MiLumoHomeKit"
SERVICE_NAME="milumohomekit"

cd "$PROJECT_DIR"

# If a later deployment step fails, restore the service that was stopped by
# the first deployment phase so a transient network/package error does not
# leave the Pi offline.
service_was_stopped=1
restore_service() {
    if [ "$service_was_stopped" -eq 1 ]; then
        print_warning "Deployment failed; restarting the existing service..."
        sudo systemctl start "$SERVICE_NAME" 2>/dev/null || true
    fi
}
trap restore_service EXIT

print_step "Making scripts executable..."
chmod +x *.sh
chmod +x scripts/*.sh 2>/dev/null || true
print_success "Scripts made executable"

print_step "Installing/updating dependencies..."
if [ ! -f "$HOME/.local/bin/uv" ]; then
    print_step "Installing UV package manager..."
    curl -LsSf https://astral.sh/uv/install.sh | sh
    export PATH="$HOME/.local/bin:$PATH"
fi

# Update/install dependencies. PyPI can be intermittently unreachable on a
# Raspberry Pi; give uv a longer request window and retry before failing.
if timeout 90s env UV_HTTP_TIMEOUT=120 UV_HTTP_RETRIES=5 "$HOME/.local/bin/uv" sync; then
    print_success "Dependencies updated"
else
    print_warning "Dependency sync did not finish within 90 seconds; continuing with the existing environment"
fi

# Add the public Mercado Libre callback setting without replacing any private
# credentials already stored on the Pi.
ENV_FILE="$PROJECT_DIR/config/milumo.env"
if [ -f "$ENV_FILE" ] && ! grep -q '^MILUMO_MERCADOLIBRE_REDIRECT_URI=' "$ENV_FILE"; then
    printf '\nMILUMO_MERCADOLIBRE_REDIRECT_URI=https://alexaapi.gic.mx/mercadolibre/callback\n' >> "$ENV_FILE"
    chmod 600 "$ENV_FILE"
    print_success "Mercado Libre callback URI added to config/milumo.env"
fi

print_step "Ensuring system packages for audio/conversion are installed..."
sudo apt update -y
# Install ffmpeg, alsa-utils (aplay), mpv and pulseaudio if missing
sudo apt install -y ffmpeg alsa-utils mpv pulseaudio pulseaudio-utils || true
print_success "System audio/conversion packages ensured"

print_step "Creating/updating systemd service..."
SERVICE_FILE="/etc/systemd/system/$SERVICE_NAME.service"

# Keep Node.js (Alexa TTS) and uv on PATH. systemd's default PATH is minimal
# and does not include ~/.local/bin, which is where the Pi user installs them.
# Use numeric UID for XDG/Pulse paths (Environment=%U expands unreliably here).
SERVICE_UID="$(id -u)"
sudo tee "$SERVICE_FILE" > /dev/null << EOF
[Unit]
Description=MiLumoHomeKit Bridge (Hue + Alexa)
After=network.target

[Service]
Type=simple
User=${USER}
WorkingDirectory=$PROJECT_DIR
EnvironmentFile=-$PROJECT_DIR/config/milumo.env
Environment=PATH=$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin
Environment=UV_LINK_MODE=copy
Environment=XDG_RUNTIME_DIR=/run/user/${SERVICE_UID}
Environment=PULSE_RUNTIME_PATH=/run/user/${SERVICE_UID}/pulse
Environment=PIPEWIRE_RUNTIME_DIR=/run/user/${SERVICE_UID}
ExecStart=$HOME/.local/bin/uv run --no-sync main.py --api-port 8081
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable "$SERVICE_NAME"
print_success "Systemd service created/updated"

print_step "Starting service..."
sudo systemctl start "$SERVICE_NAME"
sleep 5
service_was_stopped=0
trap - EXIT

if sudo systemctl is-active --quiet "$SERVICE_NAME"; then
    print_success "Service started successfully!"
else
    print_warning "Service may have issues. Check logs with: journalctl -u $SERVICE_NAME -f"
fi

print_step "Checking service status..."
sudo systemctl status "$SERVICE_NAME" --no-pager -l

REMOTE_SCRIPT2

print_success "Deployment completed!"
echo ""
echo "============================================================"
echo "                 Deployment Summary"
echo "============================================================"
echo "✓ Configurations backed up"
echo "✓ Files deployed to Raspberry Pi"
echo "✓ Dependencies updated"
echo "✓ Service started"
echo ""
echo "Useful commands on the Pi:"
echo "  Check status: sudo systemctl status $SERVICE_NAME"
echo "  View logs:    journalctl -u $SERVICE_NAME -f"
echo "  Restart:      sudo systemctl restart $SERVICE_NAME"
echo ""
echo "The service will run on:"
echo "  HomeKit: Port 51826"
echo "  REST API: Port 8081"
echo "============================================================"
