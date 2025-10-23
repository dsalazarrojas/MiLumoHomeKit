#!/bin/bash

# MiLumoHomeKit Deployment Script for Raspberry Pi
# This script safely deploys the updated code to Raspberry Pi

set -e

# Configuration - using environment variables with defaults
PI_USER="${PI_USER:-pi}"
PI_HOST="${1:-${PI_HOST:-raspberrypi.local}}"  # Allow override via command line or environment variable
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

# Check if we can connect to the Pi
print_step "Testing connection to Raspberry Pi..."
if ! ssh -o ConnectTimeout=10 "$PI_USER@$PI_HOST" "echo 'Connection successful'" &>/dev/null; then
    print_error "Cannot connect to $PI_USER@$PI_HOST"
    print_error "Please check:"
    print_error "  1. Raspberry Pi is powered on and connected to network"
    print_error "  2. SSH is enabled on the Pi"
    print_error "  3. You can SSH without password (use ssh-copy-id if needed)"
    exit 1
fi
print_success "Connected to Raspberry Pi"

# Execute deployment on the Pi
ssh "$PI_USER@$PI_HOST" "bash -s" << 'REMOTE_SCRIPT'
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
scp backup_configs.sh "$PI_USER@$PI_HOST:$PROJECT_DIR/"

print_step "Running backup with updated script..."
ssh "$PI_USER@$PI_HOST" "cd $PROJECT_DIR && chmod +x backup_configs.sh && ./backup_configs.sh"

print_step "Copying remaining updated files to Raspberry Pi..."

# Create list of files to copy (exclude .git, .venv, __pycache__, etc.)
rsync -avz --progress \
    --exclude='.git' \
    --exclude='.venv' \
    --exclude='__pycache__' \
    --exclude='*.pyc' \
    --exclude='.pytest_cache' \
    --exclude='config/devices.json' \
    --exclude='config/hue_bridge.json' \
    --exclude='config/homekit_state.json' \
    --exclude='media/mp3s' \
    ./ "$PI_USER@$PI_HOST:$PROJECT_DIR/"

print_success "Files copied to Raspberry Pi"

# Continue deployment on the Pi
ssh "$PI_USER@$PI_HOST" "bash -s" << 'REMOTE_SCRIPT2'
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

print_step "Making scripts executable..."
chmod +x *.sh
print_success "Scripts made executable"

print_step "Installing/updating dependencies..."
if [ ! -f "$HOME/.local/bin/uv" ]; then
    print_step "Installing UV package manager..."
    curl -LsSf https://astral.sh/uv/install.sh | sh
    export PATH="$HOME/.local/bin:$PATH"
fi

# Update/install dependencies
"$HOME/.local/bin/uv" sync
print_success "Dependencies updated"

print_step "Creating/updating systemd service..."
SERVICE_FILE="/etc/systemd/system/$SERVICE_NAME.service"

sudo tee "$SERVICE_FILE" > /dev/null << EOF
[Unit]
Description=MiLumoHomeKit Bridge (Hue + Alexa)
After=network.target

[Service]
Type=simple
User=${USER}
WorkingDirectory=$PROJECT_DIR
ExecStart=$HOME/.local/bin/uv run main.py --api-port 8081
Restart=always
RestartSec=10
Environment=UV_LINK_MODE=copy

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable "$SERVICE_NAME"
print_success "Systemd service created/updated"

print_step "Starting service..."
sudo systemctl start "$SERVICE_NAME"
sleep 5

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
