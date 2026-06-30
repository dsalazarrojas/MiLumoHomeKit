#!/bin/bash

# MiLumoHomeKit Audio Test Script
# This script tests audio playback through the configured Bluetooth speaker

set -e

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

print_step() { echo -e "${BLUE}[AUDIO-TEST]${NC} $1"; }
print_success() { echo -e "${GREEN}[SUCCESS]${NC} $1"; }
print_warning() { echo -e "${YELLOW}[WARNING]${NC} $1"; }
print_error() { echo -e "${RED}[ERROR]${NC} $1"; }

# Configuration - using environment variables with defaults
JABRA_SINK="bluez_output.50_1A_A5_FA_72_77.1"
USB_AUDIO_SINK="alsa_output.usb-Generic_AB13X_USB_Audio_20210926172016-00.analog-stereo"
# Use environment variable for MEDIA_DIR with fallback to current user's home
MEDIA_DIR="${MEDIA_DIR:-$HOME/MiLumoHomeKit/media/mp3s}"
API_URL="http://localhost:8081"

# Function to detect available audio sink
detect_audio_sink() {
    if pactl list sinks short | grep -q "$JABRA_SINK"; then
        echo "$JABRA_SINK"
        return 0
    elif pactl list sinks short | grep -q "$USB_AUDIO_SINK"; then
        echo "$USB_AUDIO_SINK"
        return 0
    else
        return 1
    fi
}

echo "============================================================"
echo "        MiLumoHomeKit Audio Test Suite"
echo "============================================================"
echo ""

print_step "Checking audio environment variables..."
USER_ID=$(id -u)
REQUIRED_VARS=("XDG_RUNTIME_DIR=/run/user/$USER_ID" "PULSE_RUNTIME_PATH=/run/user/$USER_ID/pulse" "PIPEWIRE_RUNTIME_DIR=/run/user/$USER_ID")
MISSING_VARS=()

for var_def in "${REQUIRED_VARS[@]}"; do
    var_name="${var_def%%=*}"
    expected_value="${var_def#*=}"
    current_value="${!var_name}"
    
    if [ -z "$current_value" ]; then
        MISSING_VARS+=("$var_def")
        print_error "Missing: $var_name (expected: $expected_value)"
    elif [ "$current_value" != "$expected_value" ]; then
        print_warning "$var_name='$current_value' (expected: '$expected_value')"
    else
        print_success "$var_name is correctly set"
    fi
done

if [ ${#MISSING_VARS[@]} -gt 0 ]; then
    print_error ""
    print_error "❌ CRITICAL: Missing audio environment variables!"
    print_error "Audio playback will likely fail with mpv error code 2"
    print_error ""
    print_error "🔧 TO FIX for systemd service, add to /etc/systemd/system/milumohomekit.service:"
    for var in "${MISSING_VARS[@]}"; do
        print_error "   Environment=$var"
    done
    print_error ""
    print_error "Then run: sudo systemctl daemon-reload && sudo systemctl restart milumohomekit"
    print_error ""
else
    print_success "All audio environment variables are properly set"
fi
echo ""

print_step "Checking audio configuration..."
AVAILABLE_SINK=$(detect_audio_sink)
if [ $? -eq 0 ]; then
    print_success "Audio sink detected: $AVAILABLE_SINK"
    DEFAULT_SINK=$(pactl info | grep "Default Sink" | cut -d' ' -f3)
    if [ "$DEFAULT_SINK" != "$AVAILABLE_SINK" ]; then
        print_warning "Available audio sink is not the default. Running audio configuration..."
        ./audioConf.sh
    fi
    print_success "Audio configuration verified"
else
    print_error "No supported audio sinks found (Bluetooth Jabra or USB audio)"
    exit 1
fi

print_step "Test 1: System tone test..."
AVAILABLE_SINK=$(detect_audio_sink)
DEVICE_NAME=$(if [[ "$AVAILABLE_SINK" == "$JABRA_SINK" ]]; then echo "Jabra Bluetooth"; else echo "USB Audio"; fi)
echo "Playing test tone through $DEVICE_NAME (you should hear a beep)..."
speaker-test -D pulse:"$AVAILABLE_SINK" -t sine -f 1000 -l 1 -s 1 &>/dev/null
print_success "System tone test completed"

if [ -d "$MEDIA_DIR" ]; then
    print_step "Test 2: Media file playback test..."
    AVAILABLE_SINK=$(detect_audio_sink)
    
    # Test Samsung files
    if [ -f "$MEDIA_DIR/samsung_on.m4a" ]; then
        echo "Playing Samsung ON command..."
        mpv --audio-device=pipewire/"$AVAILABLE_SINK" --really-quiet "$MEDIA_DIR/samsung_on.m4a"
        sleep 1
        print_success "Samsung ON playback completed"
    fi
    
    if [ -f "$MEDIA_DIR/samsung_off.m4a" ]; then
        echo "Playing Samsung OFF command..."
        mpv --audio-device=pipewire/"$AVAILABLE_SINK" --really-quiet "$MEDIA_DIR/samsung_off.m4a"
        sleep 1
        print_success "Samsung OFF playback completed"
    fi
    
    # Test Angel files
    if [ -f "$MEDIA_DIR/angel_on.mp3" ]; then
        echo "Playing Angel ON command..."
        mpv --audio-device=pipewire/"$AVAILABLE_SINK" --really-quiet "$MEDIA_DIR/angel_on.mp3"
        sleep 1
        print_success "Angel ON playback completed"
    fi
    
    if [ -f "$MEDIA_DIR/angel_off.mp3" ]; then
        echo "Playing Angel OFF command..."
        mpv --audio-device=pipewire/"$AVAILABLE_SINK" --really-quiet "$MEDIA_DIR/angel_off.mp3"
        sleep 1
        print_success "Angel OFF playback completed"
    fi
    
    # Fast playback test using ffmpeg -> aplay (optimized 8kHz WAV)
    if command -v ffmpeg &>/dev/null && command -v aplay &>/dev/null; then
        print_step "Test 2b: Fast aplay WAV conversion/playback test (ffmpeg + aplay)"
        SR=8000
        TESTFILE=$(find "$MEDIA_DIR" -type f \( -iname "*.mp3" -o -iname "*.m4a" -o -iname "*.wav" \) | head -n 1 || true)
        if [ -n "$TESTFILE" ]; then
            BASENAME=$(basename "$TESTFILE")
            WAV_PATH="${TESTFILE%.*}.${SR}hz.wav"
            echo "Converting $BASENAME -> $(basename "$WAV_PATH") using ffmpeg..."
            ffmpeg -y -i "$TESTFILE" -ar $SR -ac 1 -acodec pcm_s16le "$WAV_PATH" &>/dev/null || true
            if [ -f "$WAV_PATH" ]; then
                echo "Playing optimized WAV with aplay (should be fast)..."
                if [ -n "$ALSA_DEVICE" ]; then
                    aplay -q -f S16_LE -r $SR -c 1 -D "$ALSA_DEVICE" "$WAV_PATH" &>/dev/null || true
                else
                    aplay -q -f S16_LE -r $SR -c 1 "$WAV_PATH" &>/dev/null || true
                fi
                print_success "aplay WAV playback completed"
            else
                print_warning "Optimized WAV not created; skipping aplay test"
            fi
        else
            print_warning "No media files found to test ffmpeg+aplay conversion"
        fi
    else
        print_warning "ffmpeg or aplay not available; skipping fast aplay WAV test"
    fi
    
else
    print_warning "Media directory not found: $MEDIA_DIR"
fi

print_step "Test 3: MiLumoHomeKit API test..."
if curl -s "$API_URL/health" &>/dev/null; then
    print_success "MiLumoHomeKit API is responding"
    
    echo "Testing Samsung device command via API..."
    RESPONSE=$(curl -s -X POST "$API_URL/alexa-devices/Samsung/command" \
        -H "Content-Type: application/json" \
        -d '{"command":"on"}')
    
    if echo "$RESPONSE" | grep -q '"success":true'; then
        print_success "API command test completed successfully"
        echo "Response: $RESPONSE"
    else
        print_warning "API command test failed"
        echo "Response: $RESPONSE"
    fi
    
else
    print_warning "MiLumoHomeKit API is not responding at $API_URL"
    print_warning "Make sure the service is running: sudo systemctl start milumohomekit"
fi

print_step "Test 4: Audio device status..."
echo ""
echo "Current Audio Configuration:"
pactl list sinks short
echo ""
echo "Default Sink: $(pactl info | grep 'Default Sink')"
AVAILABLE_SINK=$(detect_audio_sink)
if [ $? -eq 0 ]; then
    DEVICE_NAME=$(if [[ "$AVAILABLE_SINK" == "$JABRA_SINK" ]]; then echo "Jabra Bluetooth"; else echo "USB Audio"; fi)
    echo "$DEVICE_NAME Volume: $(pactl list sinks | grep -A 10 "$AVAILABLE_SINK" | grep "Volume:" | head -1)"
fi
echo ""

print_step "Test 5: Bluetooth connection status..."
bluetoothctl info 50:1A:A5:FA:72:77 | grep -E "(Connected|Name)" || print_warning "Jabra connection info not available"

echo ""
echo "============================================================"
print_success "Audio test suite completed!"
echo "============================================================"
echo ""
echo "Available test commands:"
echo "  ./audioConf.sh          - Configure audio settings"
echo "  ./audioTest.sh          - Run this test suite"
AVAILABLE_SINK=$(detect_audio_sink)
if [ $? -eq 0 ]; then
    echo "  speaker-test -D pulse:$AVAILABLE_SINK -t sine -f 1000 -l 1"
    echo "  mpv --audio-device=pipewire/$AVAILABLE_SINK [audio-file]"
else
    echo "  speaker-test -D pulse:[DETECTED_SINK] -t sine -f 1000 -l 1"
    echo "  mpv --audio-device=pipewire/[DETECTED_SINK] [audio-file]"
fi
echo ""