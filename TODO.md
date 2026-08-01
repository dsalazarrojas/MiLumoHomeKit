# MiLumoHomeKit Delivery TODO

## Current implementation status (July 2026)

- [x] Local Hue, HomeKit, URL/webhook, audio and mixed-group control.
- [x] Generic Alexa PowerController discovery for configured MiLumo devices and groups.
- [x] VLC HTTP driver (idempotent play/pause plus state readback).
- [x] ShutdownScheduler default-action driver.
- [x] Management API bearer-token guard and loopback-only default binding.
- [ ] Configure `MILUMO_MANAGEMENT_TOKEN` on the Pi and restrict the Cloudflare tunnel to `/alexa/*` and `/oauth/*`.
- [ ] Enter each machine's local ShutdownScheduler default-action URL and test it with a non-critical action first.
- [ ] Configure VLC HTTP password and verify the host firewall only accepts the Pi.
- [ ] Add CI to execute the committed `tests/` suite on supported Python versions.
- [ ] Add an audit/event log and bounded parallel group execution with per-member outcome reporting.
- [x] Add authenticated diagnostics and a local audit log for device commands.
- [x] Add a companion-app setup checklist backed by bridge diagnostics.
- [x] Restore Python regression CI.
- [ ] Add first-class VLC/ShutdownScheduler device editors to the companion app (the bridge supports both drivers now; app editing still uses the existing generic REST editor).
- [ ] Add actionable notifications after a verified shutdown endpoint contract is available.

---

# Historical Alexa Integration TODO

## 🎯 Project Goal
Extend MiLumoHomeKit to control Alexa-managed devices alongside Philips Hue lights through voice commands played via MP3 files, with a REST API for management.

## 📋 Phase 1: Core Infrastructure Setup

### 1.1 Configuration Management
- [ ] **Create `config_manager.py`**
  - [ ] Implement `load_config()` for JSON configuration files
  - [ ] Implement `save_config()` with atomic writes
  - [ ] Add configuration validation and error handling
  - [ ] Support for both `hue_config.json` and `devices.json`

- [ ] **Create `config/devices.json` structure**
  - [ ] Define JSON schema for Alexa devices
  - [ ] Add sample configuration with example devices
  - [ ] Include audio configuration section
  - [ ] Add validation schema

- [ ] **Update main.py argument parsing**
  - [ ] Add `--test-mode` flag with options: `alexa`, `hue`, `combined`
  - [ ] Add `--mp3-directory` argument
  - [ ] Add `--audio-output` argument
  - [ ] Update help text and examples

### 1.2 Audio Playback System
- [ ] **Create `mp3_player.py`**
  - [ ] Implement `play_mp3(file_path, volume=None)` function
  - [ ] Use subprocess to interface with omxplayer
  - [ ] Add non-blocking playback with threading
  - [ ] Implement playback queue for sequential commands
  - [ ] Add timeout handling for stuck processes
  - [ ] Error handling for missing files and audio failures

- [ ] **Audio system validation**
  - [ ] Check for omxplayer installation
  - [ ] Validate audio output configuration
  - [ ] Test Bluetooth speaker connectivity
  - [ ] Add audio device health checks

### 1.3 Alexa Device Management
- [ ] **Create `alexa_device_manager.py`**
  - [ ] Define `AlexaDevice` class with validation
  - [ ] Implement device CRUD operations
  - [ ] Add `execute_alexa_command(device_name, command_key)` method
  - [ ] Implement command queueing system
  - [ ] Add device lookup and validation methods
  - [ ] Persist changes to `config/devices.json`

- [ ] **Command execution pipeline**
  - [ ] Validate device exists and command is available
  - [ ] Queue management with priority support
  - [ ] MP3 file path resolution
  - [ ] Error handling and logging
  - [ ] Command status tracking

## 📋 Phase 2: HomeKit Integration

### 2.1 Custom Alexa Accessories
- [ ] **Create `alexa_accessory.py`**
  - [ ] Implement `AlexaLightbulb(Accessory)` class
  - [ ] Implement `AlexaSwitch(Accessory)` class
  - [ ] Add proper HomeKit characteristics and services
  - [ ] Implement setter callbacks for voice commands
  - [ ] Add device type mapping (light, tv, switch, etc.)

- [ ] **Accessory state management**
  - [ ] Immediate state updates on HomeKit commands
  - [ ] No polling implementation (as requested)
  - [ ] State persistence across restarts
  - [ ] Error state handling

### 2.2 Combined Bridge Architecture
- [ ] **Create `combined_bridge.py`**
  - [ ] Implement `CombinedBridge(Bridge)` class
  - [ ] Add methods to dynamically add accessories
  - [ ] Implement graceful shutdown for all accessories
  - [ ] Add accessory management and lifecycle handling

- [ ] **Update main.py orchestration**
  - [ ] Integrate HueClient and AlexaDeviceManager
  - [ ] Create unified AccessoryDriver setup
  - [ ] Add test mode functionality for selective loading
  - [ ] Implement graceful shutdown handling

## 📋 Phase 3: REST API Development

### 3.1 Flask API Server
- [ ] **Create `rest_api_server.py`**
  - [ ] Set up Flask application with proper error handling
  - [ ] Implement threaded server to avoid blocking HomeKit
  - [ ] Add CORS support for web interface access
  - [ ] Implement proper logging and request tracking

### 3.2 Device Management Endpoints
- [ ] **GET /alexa-devices** - List all devices
- [ ] **POST /alexa-devices** - Add new device
- [ ] **PUT /alexa-devices/{name}** - Update existing device
- [ ] **DELETE /alexa-devices/{name}** - Remove device
- [ ] **POST /alexa-devices/{name}/command** - Execute command

### 3.3 File Management Endpoints
- [ ] **POST /upload-mp3** - Upload MP3 files
  - [ ] Implement multipart file upload handling
  - [ ] Add file validation (format, size, duration)
  - [ ] Secure file storage with sanitized names
  - [ ] Generate unique filenames to prevent conflicts

- [ ] **GET /mp3-files** - List available MP3 files
- [ ] **DELETE /mp3-files/{filename}** - Remove MP3 file

### 3.4 System Management Endpoints
- [ ] **GET /status** - System health and status
- [ ] **POST /restart** - Restart bridge (for new devices)
- [ ] **GET /logs** - Recent system logs
- [ ] **POST /test-audio** - Test audio output

## 📋 Phase 4: Testing & Validation

### 4.1 Unit Testing
- [ ] **Create test suite structure**
  - [ ] Test configuration management
  - [ ] Test Alexa device operations
  - [ ] Test MP3 playback (with mocking)
  - [ ] Test REST API endpoints

### 4.2 Integration Testing
- [ ] **Test mode validation**
  - [ ] Verify `--test-mode alexa` only loads Alexa devices
  - [ ] Verify `--test-mode hue` only loads Hue devices
  - [ ] Verify `--test-mode combined` loads both
  - [ ] Test graceful degradation when services are unavailable

### 4.3 Hardware Testing
- [ ] **Audio system testing**
  - [ ] Bluetooth speaker connectivity
  - [ ] MP3 playback quality and volume
  - [ ] Command queueing under load
  - [ ] Audio conflicts and recovery

- [ ] **HomeKit integration testing**
  - [ ] Device discovery in Home app
  - [ ] Voice command execution via Siri
  - [ ] State synchronization
  - [ ] Multiple device control

## 📋 Phase 5: Documentation & Deployment

### 5.1 Documentation Updates
- [ ] **Update README.md**
  - [ ] Add Alexa integration documentation
  - [ ] Update installation instructions
  - [ ] Add REST API documentation
  - [ ] Include troubleshooting section

- [ ] **Update installation scripts**
  - [ ] Modify `installDaemon.sh` for new dependencies
  - [ ] Add omxplayer installation
  - [ ] Add Bluetooth setup instructions

### 5.2 Configuration Templates
- [ ] **Create example configurations**
  - [ ] Sample `devices.json` with common devices
  - [ ] Audio configuration examples
  - [ ] Device type templates

### 5.3 Deployment Validation
- [ ] **Test complete installation process**
  - [ ] Fresh Pi installation
  - [ ] Service startup and reliability
  - [ ] HomeKit pairing with new accessories
  - [ ] REST API accessibility

## 🔧 Technical Specifications

### Dependencies to Add
```bash
uv add flask flask-restful omxplayer-wrapper
```

### Directory Structure
```
MiLumoHomeKit/
├── config/
│   ├── devices.json          # Alexa device configurations
│   ├── hue_config.json       # Existing Hue config
│   └── hap_config.json       # Existing HomeKit config
├── media/
│   └── mp3s/                 # MP3 voice commands
├── alexa_device_manager.py   # Alexa device management
├── alexa_accessory.py        # HomeKit accessories for Alexa
├── combined_bridge.py        # Unified HomeKit bridge
├── config_manager.py         # Configuration handling
├── mp3_player.py             # Audio playback
├── rest_api_server.py        # REST API server
└── main.py                   # Updated orchestrator
```

### Command Line Examples
```bash
# Test only Alexa devices
uv run main.py --test-mode alexa --debug

# Test only Hue devices  
uv run main.py --test-mode hue --debug

# Production mode with custom MP3 directory
uv run main.py --test-mode combined --mp3-directory /home/pi/voice_commands

# API server on custom port
uv run main.py --api-port 8080 --debug
```

## 🎯 Success Criteria
- [ ] Alexa devices appear in Home app alongside Hue lights
- [ ] Voice commands execute reliably through MP3 playback
- [ ] REST API allows complete device management
- [ ] Test modes work correctly for development
- [ ] System runs stably on Raspberry Pi 2W
- [ ] Easy deployment and configuration

## 📝 Notes
- Restart required for new HomeKit accessories (acceptable limitation)
- MP3 files should be high quality for reliable Alexa recognition
- Bluetooth audio setup is OS-level configuration
- Queue system prevents audio command conflicts
- Test modes essential for development and debugging
