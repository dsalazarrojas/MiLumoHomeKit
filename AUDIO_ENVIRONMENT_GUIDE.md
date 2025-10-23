# Audio Environment Configuration Guide

## Critical Audio Environment Variables for SystemD Service

**⚠️ REQUIRED**: The following environment variables are ESSENTIAL for audio playback when running MiLumoHomeKit as a systemd service:

```bash
Environment=XDG_RUNTIME_DIR=/run/user/1000
Environment=PULSE_RUNTIME_PATH=/run/user/1000/pulse
Environment=PIPEWIRE_RUNTIME_DIR=/run/user/1000
Environment=PULSE_SERVER=unix:/run/user/1000/pulse/native
```

## Why These Are Required

When MiLumoHomeKit runs as a user session, it automatically inherits audio session environment variables. However, when running as a systemd service, these variables are not available, causing mpv to fail with error code 2.

## Symptoms of Missing Environment Variables

- ✅ Audio works when run manually: `./main.py`
- ❌ Audio fails when run as service: `systemctl start milumohomekit`
- 📋 Logs show: "mpv error code 2"
- 📋 REST API returns success but no audio plays

## Installation Script Automation

The `installDaemon.sh` script automatically:

1. **Detects user ID**: Uses `$(id -u)` to get the correct user ID
2. **Sets environment variables**: Automatically adds all required variables to service file
3. **Validates installation**: Provides clear documentation and testing

## Manual Fix Instructions

If audio environment variables are missing:

### 1. Edit Service File
```bash
sudo systemctl edit milumohomekit --full
```

### 2. Add Environment Variables
Add these lines to the `[Service]` section:
```bash
Environment=XDG_RUNTIME_DIR=/run/user/1000
Environment=PULSE_RUNTIME_PATH=/run/user/1000/pulse  
Environment=PIPEWIRE_RUNTIME_DIR=/run/user/1000
Environment=PULSE_SERVER=unix:/run/user/1000/pulse/native
```

### 3. Reload and Restart
```bash
sudo systemctl daemon-reload
sudo systemctl restart milumohomekit
```

## Automated Environment Checking

The system automatically validates environment variables:

### On Service Startup
- **main.py**: Checks environment variables at startup
- **Logs errors**: Provides detailed fix instructions if missing
- **Shows success**: Confirms when properly configured

### In Audio Test Script
- **audioTest.sh**: Validates environment before testing
- **Shows warnings**: Identifies missing or incorrect variables
- **Provides fixes**: Shows exact commands to resolve issues

## Testing Audio Environment

### Quick Test
```bash
./audioTest.sh
```

### Manual Test
```bash
# Test environment variables
env | grep -E "(XDG_RUNTIME_DIR|PULSE_|PIPEWIRE_)"

# Test audio command
mpv --audio-device=pipewire/alsa_output.usb-Generic_AB13X_USB_Audio_20210926172016-00.analog-stereo media/mp3s/samsung_on.m4a
```

### Service Test
```bash
# Test via REST API
curl -X POST http://localhost:8081/alexa-devices/Samsung/command \
  -H 'Content-Type: application/json' \
  -d '{"command": "on"}'

# Check logs for success
journalctl -u milumohomekit --since '30 seconds ago' | grep "Successfully played"
```

## Audio System Detection

The system automatically detects:
- **PipeWire**: Modern audio system (used by current Raspberry Pi OS)
- **PulseAudio**: Legacy audio system
- **USB Audio**: AB13X Headset Adapter (preferred device)
- **Bluetooth**: Jabra SPEAK 510 USB (secondary option)

## File Locations

- **Service File**: `/etc/systemd/system/milumohomekit.service`
- **Installation Script**: `./installDaemon.sh`
- **Audio Test**: `./audioTest.sh`
- **Audio Config**: `./audioConf.sh`
- **Main Application**: `./main.py`

## Example Complete Service File

```ini
[Unit]
Description=MiLumoHomeKit Bridge (Hue + Alexa)
After=network.target network-online.target
Wants=network-online.target

[Service]
Type=simple
User=pi
Group=pi
WorkingDirectory=/home/pi/MiLumoHomeKit
ExecStart=/home/pi/.local/bin/uv run main.py --api-port 8081
Restart=always
RestartSec=10
TimeoutStartSec=300
TimeoutStopSec=30
KillSignal=SIGTERM
KillMode=mixed
Environment=UV_LINK_MODE=copy
Environment=PATH=/home/pi/.local/bin:/usr/local/bin:/usr/bin:/bin
Environment=XDG_RUNTIME_DIR=/run/user/1000
Environment=PULSE_RUNTIME_PATH=/run/user/1000/pulse
Environment=PIPEWIRE_RUNTIME_DIR=/run/user/1000
Environment=PULSE_SERVER=unix:/run/user/1000/pulse/native
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
```

## Troubleshooting

### Problem: No audio plays, logs show success
**Solution**: Check environment variables in service file

### Problem: "mpv error code 2"  
**Solution**: Add missing audio environment variables

### Problem: Audio works manually but not as service
**Solution**: Service missing user session environment variables

### Problem: Environment variables present but wrong values
**Solution**: Verify user ID matches `/run/user/{uid}` paths

## Prevention

1. **Always use installDaemon.sh**: Automatically configures environment
2. **Run audioTest.sh**: Validates configuration before deployment  
3. **Monitor logs**: Check for environment validation messages
4. **Document changes**: Update this guide if modifying audio system