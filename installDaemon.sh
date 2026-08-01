#\!/bin/bash

# MiLumoHomeKit Daemon Installation Script
# This script installs MiLumoHomeKit as a systemd service on Raspberry Pi
# 
# Usage: ./installDaemon.sh
# 
# What this script does:
# 1. Updates system packages
# 2. Installs required system dependencies
# 3. Installs UV package manager
# 4. Sets up the project environment
# 5. Creates and enables systemd service with audio support
# 6. Provides status information

set -e  # Exit on any error

echo "============================================================"
echo "        MiLumoHomeKit Daemon Installation Script"
echo "============================================================"
echo

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# Function to print colored output
print_step() {
    echo -e "${BLUE}[STEP]${NC} $1"
}

print_success() {
    echo -e "${GREEN}[SUCCESS]${NC} $1"
}

print_warning() {
    echo -e "${YELLOW}[WARNING]${NC} $1"
}

print_error() {
    echo -e "${RED}[ERROR]${NC} $1"
}

# Check if running as root
if [ "$EUID" -eq 0 ]; then
    print_error "Do not run this script as root. Run as the user who will own the service."
    exit 1
fi

# Get current user and directory
CURRENT_USER=$(whoami)
INSTALL_DIR="$HOME/MiLumoHomeKit"
USER_ID=$(id -u)

echo "Installation Details:"
echo "- User: $CURRENT_USER"
echo "- User ID: $USER_ID"
echo "- Install Directory: $INSTALL_DIR"
echo "- Service Name: milumohomekit"
echo

# Step 1: Update system packages
print_step "Updating system packages..."
sudo apt update && sudo apt upgrade -y
print_success "System packages updated"
echo

# Step 2: Install system dependencies
print_step "Installing system dependencies..."
# Ensure ffmpeg (for conversion) and alsa-utils (aplay) are present along with mpv/pulseaudio
sudo apt install -y libavahi-compat-libdnssd-dev python3-dev git mpv pulseaudio pulseaudio-utils ffmpeg alsa-utils
print_success "System dependencies installed (including ffmpeg and alsa-utils)"
echo

# Step 2.5: Verify audio system
print_step "Verifying audio system..."
if command -v mpv &> /dev/null; then
    print_success "mpv is available for audio playback"
else
    print_warning "mpv not found - installing mpv for audio playback"
    sudo apt install -y mpv
fi

if command -v pactl &> /dev/null; then
    print_success "PulseAudio is available for audio management"
else
    print_warning "PulseAudio not found - audio may not work properly"
fi
echo

# Step 3: Install UV package manager
print_step "Installing UV package manager..."
if command -v uv &> /dev/null; then
    print_warning "UV is already installed"
else
    curl -LsSf https://astral.sh/uv/install.sh | sh
    # Add UV to PATH for this session
    export PATH="$HOME/.local/bin:$PATH"
    print_success "UV package manager installed"
fi
echo

# Step 4: Verify installation directory
print_step "Checking installation directory..."
if [ \! -d "$INSTALL_DIR" ]; then
    print_error "MiLumoHomeKit directory not found at $INSTALL_DIR"
    print_error "Please ensure the project files are in the correct location"
    exit 1
fi

cd "$INSTALL_DIR"
print_success "Found MiLumoHomeKit at $INSTALL_DIR"
echo

# Step 5: Remove old virtual environment if it exists (architecture mismatch)
print_step "Cleaning up old virtual environment..."
if [ -d ".venv" ]; then
    print_warning "Removing existing .venv (may contain incompatible binaries)"
    rm -rf .venv
fi
print_success "Virtual environment cleaned"
echo

# Step 6: Test UV and project setup
print_step "Testing UV and project dependencies..."
source "$HOME/.local/bin/env" 2>/dev/null || true
"$HOME/.local/bin/uv" run --help > /dev/null
print_success "UV is working correctly"
echo

# Step 7: Stop existing service if running
print_step "Stopping existing service if running..."
if sudo systemctl is-active --quiet milumohomekit 2>/dev/null; then
    sudo systemctl stop milumohomekit
    print_success "Stopped existing service"
else
    print_warning "Service not currently running"
fi
echo

# Step 8: Create systemd service file with audio support
print_step "Creating systemd service with audio support..."
SERVICE_FILE="/etc/systemd/system/milumohomekit.service"

sudo tee "$SERVICE_FILE" > /dev/null << EOSERVICE
[Unit]
Description=MiLumoHomeKit Bridge (Hue + Alexa)
After=network.target network-online.target
Wants=network-online.target

[Service]
Type=simple
User=$CURRENT_USER
Group=$CURRENT_USER
WorkingDirectory=$INSTALL_DIR
EnvironmentFile=-$INSTALL_DIR/config/milumo.env
ExecStart=$HOME/.local/bin/uv run main.py --api-port 8081
Restart=always
RestartSec=10
TimeoutStartSec=300
TimeoutStopSec=30
KillSignal=SIGTERM
KillMode=mixed
Environment=UV_LINK_MODE=copy
Environment=PATH=$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin
Environment=XDG_RUNTIME_DIR=/run/user/$USER_ID
Environment=PULSE_RUNTIME_PATH=/run/user/$USER_ID/pulse
Environment=PIPEWIRE_RUNTIME_DIR=/run/user/$USER_ID
Environment=PULSE_SERVER=unix:/run/user/$USER_ID/pulse/native
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
EOSERVICE

print_success "Systemd service file created at $SERVICE_FILE"
echo

# Port 80 redirects http://raspberrypi.local to the UI on port 8081.
REDIRECT_SERVICE_FILE="/etc/systemd/system/milumo-redirect.service"
sudo tee "$REDIRECT_SERVICE_FILE" > /dev/null << EOREDIRECT
[Unit]
Description=MiLumo hostname redirect to the local web UI
After=network.target

[Service]
Type=simple
User=root
WorkingDirectory=$INSTALL_DIR
ExecStart=/usr/bin/python3 $INSTALL_DIR/scripts/milumo_redirect.py --target-host raspberrypi.local --target-port 8081
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOREDIRECT
print_success "Hostname redirect service created at $REDIRECT_SERVICE_FILE"
echo

# Step 9: Enable and start the service
print_step "Enabling systemd service..."
sudo systemctl daemon-reload
sudo systemctl enable milumohomekit
sudo systemctl enable milumo-redirect
print_success "Service enabled for auto-start on boot"
echo

# Step 10: Start the service
print_step "Starting the service..."
sudo systemctl start milumohomekit
sudo systemctl restart milumo-redirect
sleep 5  # Give it a moment to start
print_success "Service started"
echo

# Step 11: Display service status
print_step "Checking service status..."
if sudo systemctl is-active --quiet milumohomekit; then
    print_success "Service is running successfully\!"
    
    # Test audio functionality
    print_step "Testing audio functionality..."
    if [ -f "media/mp3s/samsung_on.m4a" ]; then
        echo "Testing audio playback with curl command..."
        curl -X POST http://localhost:8081/alexa-devices/Samsung/command -H 'Content-Type: application/json' -d '{"command": "on"}' 2>/dev/null || true
        sleep 3
        echo "Check the logs to see if audio played successfully:"
        echo "  journalctl -u milumohomekit --since '10 seconds ago' | grep 'Successfully played'"
    fi
else
    print_error "Service failed to start. Check logs with: journalctl -u milumohomekit -f"
    exit 1
fi
echo

# Step 12: Display useful information
echo "============================================================"
echo "                    Installation Complete\!"
echo "============================================================"
echo
echo "Service Management Commands:"
echo "  Start:   sudo systemctl start milumohomekit"
echo "  Stop:    sudo systemctl stop milumohomekit"
echo "  Restart: sudo systemctl restart milumohomekit"
echo "  Status:  sudo systemctl status milumohomekit"
echo "  Logs:    journalctl -u milumohomekit -f"
echo
echo "Project Commands:"
echo "  Status:  ./status.sh"
echo "  Manual:  $HOME/.local/bin/uv run main.py --help"
echo
echo "Audio Testing:"
echo "  Test Samsung TV: curl -X POST http://localhost:8081/alexa-devices/Samsung/command -H 'Content-Type: application/json' -d '{\"command\": \"on\"}'"
echo "  Check audio logs: journalctl -u milumohomekit --since '1 minute ago' | grep mp3_player"
echo
echo "Next Steps:"
echo "1. Check service status: sudo systemctl status milumohomekit"
echo "2. Monitor logs: journalctl -u milumohomekit -f"
echo "3. Test audio: Use the curl command above"
echo "4. Use your phone's Home app to add the HomeKit bridge"
echo "5. The service includes audio support for Bluetooth speakers"
echo
echo "The service will automatically start on system boot."
echo ""
echo "🔊 AUDIO CONFIGURATION:"
echo "The service includes these CRITICAL audio environment variables:"
echo "  - XDG_RUNTIME_DIR=/run/user/$USER_ID"
echo "  - PULSE_RUNTIME_PATH=/run/user/$USER_ID/pulse"
echo "  - PIPEWIRE_RUNTIME_DIR=/run/user/$USER_ID"
echo "  - PULSE_SERVER=unix:/run/user/$USER_ID/pulse/native"
echo ""
echo "⚠️  IMPORTANT: These environment variables are REQUIRED for audio playback!"
echo "If audio doesn't work, verify these are set in the service file."
echo "Without these, mpv will fail with error code 2 when playing audio files."
echo "============================================================"
