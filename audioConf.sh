#!/bin/bash

# MiLumoHomeKit Audio Configuration Script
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

# Audio device configuration
JABRA_MAC="50:1A:A5:FA:72:77"
JABRA_SINK="bluez_output.50_1A_A5_FA_72_77.1"
USB_AUDIO_SINK="alsa_output.usb-Generic_AB13X_USB_Audio_20210926172016-00.analog-stereo"

# Function to detect and configure best available audio sink
detect_and_configure_audio() {
    print_step "Detecting available audio devices..."
    
    # First, try to connect and use Bluetooth Jabra
    if bluetoothctl info "$JABRA_MAC" &>/dev/null; then
        print_step "Jabra Bluetooth device found, attempting to connect..."
        echo -e "connect $JABRA_MAC\nquit" | bluetoothctl
        sleep 3
        
        if pactl list sinks short | grep -q "$JABRA_SINK"; then
            print_success "Jabra Bluetooth sink detected: $JABRA_SINK"
            pactl set-default-sink "$JABRA_SINK"
            pactl set-sink-volume "$JABRA_SINK" 280%
            print_success "Configured Jabra Bluetooth as default audio device (280% volume)"
            return 0
        else
            print_warning "Jabra Bluetooth connected but audio sink not available"
        fi
    else
        print_warning "Jabra Bluetooth device not paired or not available"
    fi
    
    # Fallback to USB audio device
    if pactl list sinks short | grep -q "$USB_AUDIO_SINK"; then
        print_success "USB audio sink detected: $USB_AUDIO_SINK"
        pactl set-default-sink "$USB_AUDIO_SINK"
        pactl set-sink-volume "$USB_AUDIO_SINK" 100%
        # Export a reasonable ALSA device name for scripts that use aplay
        # Users may want to override this in their environment or config
        export ALSA_DEVICE="${ALSA_DEVICE:-plughw:1,0}"
        print_success "Configured USB audio as default audio device (100% volume)"
        echo "Exported ALSA_DEVICE=$ALSA_DEVICE (override with ALSA_DEVICE env var if necessary)"
        return 0
    else
        print_error "No supported audio devices found (neither Bluetooth Jabra nor USB audio)"
        return 1
    fi
}

echo "============================================================"
echo "        MiLumoHomeKit Audio Configuration"
echo "============================================================"
echo "Configuring audio devices (Bluetooth Jabra or USB Audio fallback)"
echo ""

print_step "Checking Bluetooth service..."
if ! systemctl is-active --quiet bluetooth; then
    print_warning "Starting Bluetooth service..."
    sudo systemctl start bluetooth
fi
print_success "Bluetooth service is running"

# Use the new detection and configuration function
if detect_and_configure_audio; then
    print_step "Verifying configuration..."
    DEFAULT_SINK=$(pactl info | grep "Default Sink" | cut -d' ' -f3)
    
    if [[ "$DEFAULT_SINK" == "$JABRA_SINK" ]]; then
        DEVICE_TYPE="Jabra Bluetooth"
        CURRENT_SINK="$JABRA_SINK"
    elif [[ "$DEFAULT_SINK" == "$USB_AUDIO_SINK" ]]; then
        DEVICE_TYPE="USB Audio"
        CURRENT_SINK="$USB_AUDIO_SINK"
    else
        print_error "Unexpected default sink: $DEFAULT_SINK"
        exit 1
    fi
    
    print_success "Audio configuration completed successfully"
    echo ""
    echo "Current Audio Configuration:"
    echo "  Device Type: $DEVICE_TYPE"
    echo "  Default Sink: $DEFAULT_SINK"
    echo "  Volume: $(pactl list sinks | grep -A 10 "$CURRENT_SINK" | grep "Volume:" | head -1)"
    echo ""
    echo "Use './audioTest.sh' to test audio playback"
else
    print_error "Failed to configure any audio device"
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