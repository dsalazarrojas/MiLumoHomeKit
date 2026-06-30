#!/bin/bash

# MiLumoHomeKit Audio Configuration Script - Raspberry Pi 2W Optimized
# This script configures Bluetooth audio for the Jabra SPEAK 510 USB

set -e

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

print_step() { echo -e "${BLUE}[AUDIO-CONF]${NC} $1"; }
print_success() { echo -e "${GREEN}[SUCCESS]${NC} $1"; }
print_warning() { echo -e "${YELLOW}[WARNING]${NC} $1"; }
print_error() { echo -e "${RED}[ERROR]${NC} $1"; }

# Configuration file for device settings
CONFIG_FILE="/home/pi/MiLumoHomeKit/config/audio_devices.conf"
LOCK_FILE="/tmp/audio_config.lock"
LOG_FILE="/var/log/milumohomekit/audio_config.log"

# Default audio device configuration
JABRA_MAC="50:1A:A5:FA:72:77"
JABRA_SINK="bluez_output.50_1A_A5_FA_72_77.1"
USB_AUDIO_SINK="alsa_output.usb-Generic_AB13X_USB_Audio_20210926172016-00.analog-stereo"

# Load configuration if exists
load_config() {
    if [[ -f "$CONFIG_FILE" ]]; then
        source "$CONFIG_FILE"
        print_step "Loaded configuration from $CONFIG_FILE"
    fi
}

# Create lock to prevent concurrent executions
acquire_lock() {
    if [[ -f "$LOCK_FILE" ]]; then
        local pid=$(cat "$LOCK_FILE")
        if kill -0 "$pid" 2>/dev/null; then
            print_error "Another audio configuration process is running (PID: $pid)"
            exit 1
        else
            rm -f "$LOCK_FILE"
        fi
    fi
    echo $$ > "$LOCK_FILE"
    trap 'rm -f "$LOCK_FILE"; exit' INT TERM EXIT
}

# Optimized Bluetooth connection with timeout
connect_bluetooth_device() {
    local mac="$1"
    local timeout=15
    
    print_step "Connecting to Bluetooth device $mac (timeout: ${timeout}s)..."
    
    # Use expect for automated bluetoothctl interaction
    timeout "$timeout" expect << EOF
spawn bluetoothctl
expect "Agent registered"
send "connect $mac\r"
expect {
    "Connection successful" { 
        send "quit\r"
        exit 0 
    }
    "Failed to connect" { 
        send "quit\r"
        exit 1 
    }
    timeout { 
        send "quit\r"
        exit 2 
    }
}
EOF
    
    return $?
}

# Optimized audio sink detection with caching
detect_and_configure_audio() {
    print_step "Detecting available audio devices..."
    
    # Check for cached sink information (valid for 30 seconds)
    local cache_file="/tmp/audio_sink_cache"
    if [[ -f "$cache_file" ]] && [[ $(($(date +%s) - $(stat -c %Y "$cache_file"))) -lt 30 ]]; then
        local cached_sink=$(cat "$cache_file")
        if pactl list sinks short | grep -q "$cached_sink"; then
            print_step "Using cached audio sink: $cached_sink"
            pactl set-default-sink "$cached_sink"
            return 0
        fi
    fi
    
    # Try Bluetooth Jabra first
    if bluetoothctl info "$JABRA_MAC" &>/dev/null; then
        if connect_bluetooth_device "$JABRA_MAC"; then
            sleep 2  # Reduced wait time
            
            if pactl list sinks short | grep -q "$JABRA_SINK"; then
                print_success "Jabra Bluetooth sink detected: $JABRA_SINK"
                pactl set-default-sink "$JABRA_SINK"
                pactl set-sink-volume "$JABRA_SINK" 280%
                echo "$JABRA_SINK" > "$cache_file"
                print_success "Configured Jabra Bluetooth as default audio device (280% volume)"
                return 0
            fi
        fi
        print_warning "Jabra Bluetooth connection failed or audio sink not available"
    fi
    
    # Fallback to USB audio device
    if pactl list sinks short | grep -q "$USB_AUDIO_SINK"; then
        print_success "USB audio sink detected: $USB_AUDIO_SINK"
        pactl set-default-sink "$USB_AUDIO_SINK"
        pactl set-sink-volume "$USB_AUDIO_SINK" 100%
        echo "$USB_AUDIO_SINK" > "$cache_file"
        # Export a reasonable ALSA device name for scripts that use aplay
        export ALSA_DEVICE="${ALSA_DEVICE:-plughw:1,0}"
        print_success "Configured USB audio as default audio device (100% volume)"
        log_message "INFO" "Exported ALSA_DEVICE=$ALSA_DEVICE"
        return 0
    fi
    
    print_error "No supported audio devices found"
    return 1
}

# Logging function
log_message() {
    local level="$1"
    local message="$2"
    echo "$(date '+%Y-%m-%d %H:%M:%S') [$level] $message" >> "$LOG_FILE"
}

# Main execution
main() {
    echo "============================================================"
    echo "        MiLumoHomeKit Audio Configuration (Pi 2W)"
    echo "============================================================"
    echo "Configuring audio devices (Bluetooth Jabra or USB Audio fallback)"
    echo ""
    
    # Setup
    acquire_lock
    load_config
    mkdir -p "$(dirname "$LOG_FILE")"
    log_message "INFO" "Audio configuration started"
    
    # Check system resources (Pi 2W specific)
    local mem_available=$(awk '/MemAvailable/ {print $2}' /proc/meminfo)
    if [[ $mem_available -lt 100000 ]]; then  # Less than 100MB
        print_warning "Low memory detected (${mem_available}KB). Consider freeing memory."
    fi
    
    # Bluetooth service check with systemd optimization
    print_step "Checking Bluetooth service..."
    if ! systemctl is-active --quiet bluetooth; then
        print_warning "Starting Bluetooth service..."
        sudo systemctl start bluetooth
        sleep 3  # Give service time to start
    fi
    print_success "Bluetooth service is running"
    
    # Configure audio
    if detect_and_configure_audio; then
        print_step "Verifying configuration..."
        DEFAULT_SINK=$(pactl info | grep "Default Sink" | cut -d' ' -f3)
        
        case "$DEFAULT_SINK" in
            "$JABRA_SINK")
                DEVICE_TYPE="Jabra Bluetooth"
                ;;
            "$USB_AUDIO_SINK")
                DEVICE_TYPE="USB Audio"
                ;;
            *)
                print_error "Unexpected default sink: $DEFAULT_SINK"
                log_message "ERROR" "Unexpected default sink: $DEFAULT_SINK"
                exit 1
                ;;
        esac
        
        print_success "Audio configuration completed successfully"
        log_message "INFO" "Audio configured: $DEVICE_TYPE ($DEFAULT_SINK)"
        
        echo ""
        echo "Current Audio Configuration:"
        echo "  Device Type: $DEVICE_TYPE"
        echo "  Default Sink: $DEFAULT_SINK"
        echo "  Volume: $(pactl list sinks | grep -A 10 "$DEFAULT_SINK" | grep "Volume:" | head -1)"
        echo ""
        echo "Use './audioTest.sh' to test audio playback"
    else
        print_error "Failed to configure any audio device"
        log_message "ERROR" "Failed to configure any audio device"
        echo ""
        echo "Troubleshooting steps:"
        echo "1. For Bluetooth Jabra:"
        echo "   bluetoothctl"
        echo "   scan on"
        echo "   pair $JABRA_MAC"
        echo "   trust $JABRA_MAC"
        echo "2. For USB Audio: Check if USB device is properly connected"
        exit 1
    fi
    
    echo "============================================================"
}

# Check if running as root for system operations
if [[ $EUID -eq 0 ]]; then
    print_warning "Running as root. Consider using sudo only when necessary."
fi

# Install expect if not available (Pi 2W optimization)
if ! command -v expect &> /dev/null; then
    print_warning "Installing expect for Bluetooth automation..."
    sudo apt-get update -qq && sudo apt-get install -y expect
fi

main "$@"