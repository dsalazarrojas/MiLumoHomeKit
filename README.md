# MiLumoHomeKit - Combined Hue and Voice Assistant HomeKit Bridge

MiLumoHomeKit is a versatile HomeKit bridge that seamlessly integrates your Philips Hue lights and devices controlled by voice assistants like Alexa and Google Home into Apple's HomeKit ecosystem. This allows you to control a wide range of smart home devices, including those not natively compatible with HomeKit, using Siri and the Home app on your Apple devices.

The bridge is built with Python and is designed to run on a low-power device like a Raspberry Pi (including the Raspberry Pi Zero 2 W), providing a centralized and always-on solution for your smart home.

## Project Motivation

The primary motivation for this project was to extend the life of the original Philips Hue Bridge (V1). After official support for the V1 bridge was discontinued, it lost its ability to integrate with Siri, Alexa, and other modern smart home platforms. MiLumoHomeKit was created to bridge this gap, allowing users to continue using their existing Hue devices with the latest smart home technologies. By emulating a HomeKit device, this project brings modern voice control and automation capabilities back to the legacy Hue ecosystem, all from within the Apple Home environment.

Furthermore, the voice integration feature was developed to bring non-HomeKit compatible devices into the Apple ecosystem. Many smart devices have excellent Alexa or Google Home integrations but lack native HomeKit support. This project bridges that gap, allowing you to control these devices using Siri and the Home app, providing a unified control experience for your entire smart home.

## Features

- **Legacy Philips Hue Support**: Specifically tested with the Philips Hue Bridge V1, bringing Siri control back to officially unsupported hardware. The integration currently supports on/off control.
- **Universal Voice Assistant Control**: Controls any device managed by Alexa, Google Home, or any other voice assistant by playing voice commands through a connected speaker. Any command that can be spoken to your voice assistant can be automated through this bridge.
- **Unified HomeKit Experience**: Publishes all your connected devices (Hue and voice-controlled) to the Siri HomeKit ecosystem, allowing you to control them from any of your Apple devices (iPhone, iPad, Mac, Apple Watch, HomePod).
- **Combined Bridge**: Presents both Hue and voice-controlled devices under a single bridge in the Home app for a clean and unified experience.
- **REST API**: A comprehensive REST API for managing devices, audio files, and system status.
- **MiLumo Companion App**: A companion app for iOS, iPadOS, macOS, and watchOS is available to manage all your devices, making configuration and control even easier.
- **Easy Installation**: Comes with shell scripts for easy installation and setup of the application as a systemd service on a Raspberry Pi.
- **Lightweight**: Optimized to run on low-power devices, including the Raspberry Pi Zero 2 W.
- **HomeKit Native**: Devices appear as native HomeKit accessories, allowing for control via Siri, the Home app, and inclusion in automations and scenes.

## How It Works

MiLumoHomeKit employs a dual-approach to bridge different smart home ecosystems into HomeKit:

1.  **Philips Hue**: It communicates directly with the Philips Hue bridge over your local network using the official Hue API. It discovers all lights and mirrors their state in HomeKit, allowing for real-time control and status updates.

2.  **Voice Assistant Devices**: For devices controlled by Alexa, Google Home, or others, the bridge uses a clever workaround. It plays pre-recorded MP3 files of voice commands (e.g., "Alexa, turn on the living room TV" or "Hey Google, set the thermostat to 22 degrees") through a speaker connected to the Raspberry Pi. The respective voice assistant hears these commands and executes them. This method allows for the control of any device that can be controlled by a voice command.

The entire system is managed by a central Python application that runs as a service on your Raspberry Pi, ensuring it's always available.

## Installation on Raspberry Pi

These instructions will guide you through setting up MiLumoHomeKit on a Raspberry Pi.

### Prerequisites

- A Raspberry Pi (Raspberry Pi Zero 2 W or newer) with Raspberry Pi OS installed.
- A Philips Hue bridge on the same network.
- An Amazon Echo, Google Home, or other voice assistant device within hearing distance of the Raspberry Pi's speaker.
- A speaker connected to the Raspberry Pi (either via the 3.5mm jack or Bluetooth).

### Step 1: Clone the Repository

Connect to your Raspberry Pi via SSH and clone the MiLumoHomeKit repository:

```bash
git clone https://github.com/dsalazarrojas/MiLumoHomeKit.git
cd MiLumoHomeKit
```

### Step 2: Run the Installation Script

The `installDaemon.sh` script will install all necessary dependencies, configure the environment, and set up the application as a systemd service.

Run the script as a regular user (not root):

```bash
chmod +x installDaemon.sh
./installDaemon.sh
```

This script will:
- Update your system packages.
- Install dependencies like `git`, `python3`, `pip`, and `libavahi-compat-libdnssd-dev`.
- Set up a Python virtual environment.
- Install the required Python packages.
- Create a `milumohomekit.service` file in `/etc/systemd/system/`.
- Enable and start the service.

### Step 3: Configure Audio

The bridge needs to play audio to control Alexa devices. The `audioConf.sh` script helps configure the audio output.

1.  **Connect your speaker**: Connect your speaker to the Raspberry Pi via the 3.5mm audio jack or pair a Bluetooth speaker.

2.  **Run the audio configuration script**:

    ```bash
    chmod +x audioConf.sh
    ./audioConf.sh
    ```

    This script will guide you through selecting and testing your audio output device.

3.  **Test audio environment** (recommended):

    ```bash
    chmod +x audioTest.sh
    ./audioTest.sh
    ```

    This comprehensive test verifies that audio environment variables are properly configured for the systemd service.

#### Audio Environment Variables (Critical for Service Mode)

**⚠️ IMPORTANT**: For audio playback to work when running as a systemd service, the following environment variables MUST be set in the service file:

```bash
Environment=XDG_RUNTIME_DIR=/run/user/1000
Environment=PULSE_RUNTIME_PATH=/run/user/1000/pulse
Environment=PIPEWIRE_RUNTIME_DIR=/run/user/1000
Environment=PULSE_SERVER=unix:/run/user/1000/pulse/native
```

The `installDaemon.sh` script automatically configures these, but if you experience audio issues (mpv error code 2), verify these are present in `/etc/systemd/system/milumohomekit.service`.

**Symptoms of missing environment variables:**
- Audio works when run manually but fails as a service
- Logs show "mpv error code 2" 
- Commands execute successfully but no audio plays

**To fix manually:**
1. Edit the service file: `sudo systemctl edit milumohomekit --full`
2. Add the environment variables above
3. Reload and restart: `sudo systemctl daemon-reload && sudo systemctl restart milumohomekit`

### Step 4: Configure the Bridge

Configuration is done through JSON files in the `config` directory.

#### Philips Hue

The first time you run the bridge, it will attempt to automatically discover your Hue bridge. You will be prompted to press the link button on your Hue bridge to authorize the application. The connection details will be saved in `config/hue_config.json`.

If your router or Wi-Fi changes and the Hue Bridge gets a new IP address, update `config/hue_config.json` or start the app with `--bridge-ip <new-ip>`. The bridge now falls back to rediscovery when a saved IP is no longer reachable.

#### Alexa Devices

Alexa devices are configured in `config/devices.json`. You need to create this file and add your devices. Here is an example:

```json
{
    "alexa_devices": [
        {
            "name": "Living Room TV",
            "type": "tv",
            "commands": {
                "on": "living_room_tv_on.mp3",
                "off": "living_room_tv_off.mp3"
            }
        },
        {
            "name": "Bedroom Fan",
            "type": "fan",
            "commands": {
                "on": "bedroom_fan_on.mp3",
                "off": "bedroom_fan_off.mp3"
            }
        }
    ]
}
```

- **`name`**: The name of the device as it will appear in HomeKit.
- **`type`**: The type of accessory to create in HomeKit. Supported types are `light`, `switch`, `fan`, and `tv`.
- **`commands`**: A dictionary mapping actions (`on`, `off`) to the MP3 file that should be played for that action.

For Alexa-only devices that you want Siri to control without MP3 playback, commands can also use Alexa trigger events:

```json
{
    "name": "Angel",
    "type": "light",
    "commands": {
        "on": { "type": "alexa_trigger" },
        "off": { "type": "alexa_trigger" }
    }
}
```

This mode requires the Alexa Smart Home skill to have `Send Alexa Events` enabled and linked. MiLumo will then expose a separate Alexa routine trigger endpoint such as `Angel Trigger`, and HomeKit can continue showing the Siri-facing accessory as `Angel`.

### Step 5: Add Audio Files

You need to record the voice commands for your Alexa devices and save them as MP3 files.

1.  Record the commands (e.g., using your phone's voice recorder).
2.  Name the files as you specified in `config/devices.json`.
3.  Place the MP3 files in the `media/mp3s` directory.

You can also use the REST API to upload MP3 files.

### Step 6: Add the Bridge to HomeKit

1.  Open the **Home** app on your iPhone or iPad.
2.  Tap the **+** icon and select **Add Accessory**.
3.  Scan the QR code displayed in the terminal when you first run the application, or when you view the service logs: `journalctl -u milumohomekit.service -n 50`.
4.  Follow the on-screen instructions to add the bridge and your devices to HomeKit.

## HomeKit Integration

MiLumoHomeKit exposes the following to HomeKit:

- **Philips Hue Lights**: All lights connected to your Hue bridge will appear as standard lightbulbs in HomeKit, with on/off and brightness control.
- **Alexa Devices**:
    - Devices with type `light` will appear as lightbulbs.
    - Devices with type `switch` will appear as switches.
    - Devices with type `fan` will appear as fans.
    - Devices with type `tv` will appear as televisions, allowing for on/off control.

All devices can be controlled via Siri, included in scenes and automations, and managed through the Home app.

## Shell Scripts

The project includes several shell scripts to simplify management:

- **`installDaemon.sh`**: Installs the application and its dependencies as a systemd service.
- **`audioConf.sh`**: Configures the audio output on the Raspberry Pi.
- **`audioTest.sh`**: Plays a test sound to verify the audio configuration.
- **`status.sh`**: Checks the status of the `milumohomekit` service.
- **`deploy_to_pi.sh`**: A script for developers to deploy code changes to the Raspberry Pi from a development machine.
- **`backup_configs.sh`**: Creates a backup of your configuration files.

## REST API Documentation

The bridge runs a REST API server on port `8081` for managing Alexa devices and audio files.

### Device Endpoints

- **`GET /alexa-devices`**: Get a list of all configured Alexa devices.
- **`POST /alexa-devices`**: Add a new Alexa device.
    - **Body**: JSON object with `name`, `type`, and `commands`.
- **`PUT /alexa-devices/{name}`**: Update an existing Alexa device.
    - **Body**: JSON object with the fields to update.
- **`DELETE /alexa-devices/{name}`**: Remove an Alexa device.
- **`POST /alexa-devices/{name}/command`**: Execute a command for a device.
    - **Body**: `{"command": "on"}` or `{"command": "off"}`.

**Example: Add a new device**

```bash
curl -X POST http://localhost:8081/alexa-devices -H "Content-Type: application/json" -d '{
    "name": "Office Heater",
    "type": "switch",
    "commands": {
        "on": "heater_on.mp3",
        "off": "heater_off.mp3"
    }
}'
```

### MP3 File Endpoints

- **`GET /mp3-files`**: Get a list of all available MP3 files.
- **`POST /upload-mp3`**: Upload a new MP3 file.
    - **Body**: `multipart/form-data` with a `file` field.
- **`DELETE /mp3-files/{filename}`**: Delete an MP3 file.

**Example: Upload an MP3 file**

```bash
curl -X POST http://localhost:8081/upload-mp3 -F "file=@/path/to/your/heater_on.mp3"
```

### System Endpoints

- **`GET /status`**: Get the system status.
- **`POST /test-audio`**: Play a test audio file.

## Troubleshooting

- **Service not starting**: Check the logs with `journalctl -u milumohomekit.service -f` for errors.
- **HomeKit not finding the bridge**: Ensure your Raspberry Pi and your Apple device are on the same network. Make sure the `milumohomekit` service is running.
- **Alexa commands not working**:
    - Check that the speaker is connected and configured correctly using `audioTest.sh`.
    - Ensure the MP3 files are in the `media/mp3s` directory and the filenames match the configuration.
    - Check the volume of the speaker.
    - Make sure the Alexa device can hear the speaker clearly.

## Contributing

Contributions are welcome! Please feel free to submit a pull request or open an issue on GitHub.

## License

This project is licensed under the GPL-3.0 License. See the `LICENSE` file for details.
