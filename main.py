#!/usr/bin/env python3
"""
MiLumoHomeKit - Combined Home Automation Bridge

A HomeKit bridge that exposes both Philips Hue lights and Alexa-controlled 
devices as HomeKit accessories using the hap-python library.
"""

import logging
import signal
import sys
import os
import time
import threading
import argparse
from typing import Optional, List
from pathlib import Path

from pyhap.accessory_driver import AccessoryDriver

# Import existing Hue modules
from hue_client import HueClient, HueClientError, HueDiscoveryError, HueAuthenticationError
from hue_light_accessory import HueLightbulb

# Import new modules
from config_manager import ConfigManager
from alexa_device_manager import AlexaDeviceManager
from alexa_accessory import create_alexa_accessory
from combined_bridge import CombinedBridge
from rest_api_server import RestAPIServer

# Import notification and TTS modules
from notification_manager import NotificationManager
from alexa_tts_manager import AlexaTTSManager
from tuya_client import TuyaClient, TuyaClientError
from tuya_event_monitor import TuyaEventMonitor
from tuya_pulsar import TuyaPulsarConsumer
from hue_reconnect_manager import HueReconnectManager
from connection_health import ConnectionHealthService
from audit_log import AuditLog

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler('hue_homekit_bridge.log')
    ]
)

logger = logging.getLogger(__name__)

def setup_audio_environment(auto_register: bool = True):
    """
    Check and optionally register audio environment variables for mpv/audio playback.
    
    Args:
        auto_register: If True, automatically set missing environment variables
    """
    required_audio_vars = {
        'XDG_RUNTIME_DIR': '/run/user/{uid}',
        'PULSE_RUNTIME_PATH': '/run/user/{uid}/pulse',
        'PIPEWIRE_RUNTIME_DIR': '/run/user/{uid}'
    }
    
    user_id = os.getuid()
    missing_vars = []
    set_vars = []
    
    logger.info("🔊 Audio Environment: Checking audio environment variables...")
    
    for var_name, expected_pattern in required_audio_vars.items():
        var_value = os.environ.get(var_name)
        expected_value = expected_pattern.format(uid=user_id)
        
        if not var_value:
            missing_vars.append((var_name, expected_value))
            if auto_register:
                # Set the environment variable
                os.environ[var_name] = expected_value
                set_vars.append(f"{var_name}={expected_value}")
                logger.info(f"🔧 Audio Environment: Set {var_name}={expected_value}")
        elif var_value != expected_value:
            logger.warning(f"🔊 Audio Environment: {var_name}='{var_value}' (expected: '{expected_value}')")
        else:
            logger.debug(f"✅ Audio Environment: {var_name}={var_value}")
    
    if missing_vars and not auto_register:
        logger.error("❌ CRITICAL AUDIO ENVIRONMENT ISSUE:")
        logger.error("🔊 Missing audio environment variables for audio playback:")
        for var_name, expected_value in missing_vars:
            logger.error(f"   {var_name}={expected_value}")
        logger.error("")
        logger.error("⚠️  Audio playback will likely FAIL with 'error code 2' from mpv!")
        logger.error("")
        logger.error("🔧 TO FIX for systemd service: Add these lines to /etc/systemd/system/milumohomekit.service:")
        for var_name, expected_value in missing_vars:
            logger.error(f"   Environment={var_name}={expected_value}")
        logger.error("")
        logger.error("Then run: sudo systemctl daemon-reload && sudo systemctl restart milumohomekit")
        logger.error("=========================================================================")
    elif set_vars:
        logger.info(f"🔧 Audio Environment: Automatically registered {len(set_vars)} audio environment variables")
        logger.info("✅ Audio environment variables are now configured for mpv playback")
        
        # Verify runtime directories exist
        runtime_dirs_to_check = [
            os.environ.get('XDG_RUNTIME_DIR'),
            os.path.dirname(os.environ.get('PULSE_RUNTIME_PATH', '')),
            os.environ.get('PIPEWIRE_RUNTIME_DIR')
        ]
        
        for runtime_dir in runtime_dirs_to_check:
            if runtime_dir and not os.path.exists(runtime_dir):
                logger.warning(f"⚠️  Audio Environment: Runtime directory does not exist: {runtime_dir}")
                logger.warning("   This may cause audio playback issues")
        
    else:
        logger.info("✅ Audio environment variables are already properly configured")

def check_audio_environment():
    """
    Legacy function - now calls setup_audio_environment with auto_register=False
    for backward compatibility.
    """
    setup_audio_environment(auto_register=False)

# Configuration
CONFIG_DIR = "./config"
HAP_CONFIG_PATH = os.path.join(CONFIG_DIR, "hap_config.json")
HUE_CONFIG_PATH = os.path.join(CONFIG_DIR, "hue_config.json")
HOMEKIT_PORT = 51826
POLL_INTERVAL = 10  # seconds
API_PORT = 8080

class MiLumoHomeKitBridge:
    """Main application class for the combined Home Automation bridge."""
    
    def __init__(self, bridge_ip: Optional[str] = None, port: int = HOMEKIT_PORT, 
                 poll_interval: int = POLL_INTERVAL, test_mode: str = 'combined',
                 mp3_directory: Optional[str] = None, api_port: int = API_PORT,
                 no_mock_audio: bool = False):
        """
        Initialize the bridge application.
        
        Args:
            bridge_ip: Optional Hue Bridge IP address
            port: HomeKit server port
            poll_interval: State polling interval in seconds
            test_mode: Test mode ('hue', 'alexa', 'combined')
            mp3_directory: Directory containing MP3 files
            api_port: REST API server port
            no_mock_audio: Use real audio instead of mock player
        """
        self.bridge_ip = bridge_ip
        self.homekit_port = port
        self.poll_interval = poll_interval
        self.test_mode = test_mode
        self.mp3_directory = mp3_directory
        self.no_mock_audio = no_mock_audio
        self.api_port = api_port
        
        # Components
        self.config_manager: Optional[ConfigManager] = None
        self.hue_client: Optional[HueClient] = None
        self.alexa_device_manager: Optional[AlexaDeviceManager] = None
        self.tuya_client: Optional[TuyaClient] = None
        self.tuya_event_monitor: Optional[TuyaEventMonitor] = None
        self.tuya_pulsar_consumer: Optional[TuyaPulsarConsumer] = None
        self.driver: Optional[AccessoryDriver] = None
        self.combined_bridge: Optional[CombinedBridge] = None
        self.rest_api_server: Optional[RestAPIServer] = None
        self.notification_manager: Optional[NotificationManager] = None
        self.alexa_tts_manager: Optional[AlexaTTSManager] = None
        self.hue_reconnect_manager: Optional[HueReconnectManager] = None
        self.connection_health: Optional[ConnectionHealthService] = None
        self.audit_log = AuditLog(Path(CONFIG_DIR))
        
        # State
        self._shutdown_requested = False
        self._shutdown_complete = False
        self._hue_reconcile_lock = threading.Lock()
        
        # Ensure config directory exists
        os.makedirs(CONFIG_DIR, exist_ok=True)
        
        # Setup signal handlers
        signal.signal(signal.SIGINT, self._signal_handler)
        signal.signal(signal.SIGTERM, self._signal_handler)
        signal.signal(signal.SIGQUIT, self._signal_handler)
        
        logger.info(f"MiLumoHomeKit initialized - Mode: {test_mode}, Port: {port}")
    
    def _signal_handler(self, signum, frame):
        """Handle shutdown signals gracefully."""
        signal_names = {signal.SIGINT: 'SIGINT', signal.SIGTERM: 'SIGTERM', signal.SIGQUIT: 'SIGQUIT'}
        signal_name = signal_names.get(signum, f'Signal {signum}')
        logger.info(f"Received {signal_name}, initiating graceful shutdown...")
        
        if self._shutdown_requested:
            # Second signal - force exit
            logger.warning("Second interrupt received, forcing immediate exit...")
            os._exit(1)
        
        self._shutdown_requested = True
        self.shutdown()
        
        # Exit after shutdown
        sys.exit(0)
    
    def initialize_config_manager(self) -> bool:
        """
        Initialize the configuration manager.
        
        Returns:
            True if successful, False otherwise
        """
        try:
            logger.info("Initializing configuration manager...")
            self.config_manager = ConfigManager(CONFIG_DIR)
            logger.info("Configuration manager initialized successfully")
            return True
            
        except Exception as e:
            logger.error(f"Error initializing configuration manager: {e}")
            return False
    
    def _hue_is_required(self) -> bool:
        """Hue is only mandatory in hue-only mode. Combined mode degrades without it."""
        return self.test_mode == 'hue'

    def initialize_hue_client(self) -> bool:
        """
        Initialize Hue client connection.

        In combined mode, Hue is best-effort: failure returns False so the
        caller can continue Alexa/HomeKit/API without it. An existing client is
        preserved when a reconnect attempt fails so mid-run rebuilds are safe.
        HueClient construction already probes the bridge.
        
        Returns:
            True if successful, False otherwise
        """
        if self.test_mode == 'alexa':
            logger.info("Skipping Hue client initialization (Alexa-only mode)")
            return True

        previous = self.hue_client
            
        try:
            logger.info("Initializing Hue client...")
            if self.bridge_ip:
                logger.info(f"Using provided Hue Bridge IP: {self.bridge_ip}")
            
            # HueClient construction already probes the bridge (saved IP and/or
            # discovery). Do not run a second hard connection test here: an old
            # flaky bridge can pass the first probe and fail a follow-up timeout,
            # which previously aborted the entire combined stack (Alexa included).
            self.hue_client = HueClient(bridge_ip=self.bridge_ip, config_file=HUE_CONFIG_PATH)
            logger.info("Hue client initialized successfully")
            return True
                
        except HueDiscoveryError as e:
            logger.error(f"Hue Bridge discovery failed: {e}")
            logger.error("Please check your network connection and ensure the Hue Bridge is accessible")
            self.hue_client = previous
            return False
        except HueAuthenticationError as e:
            logger.error(f"Hue authentication failed: {e}")
            logger.error("Please press the link button on your Hue Bridge and restart the application")
            self.hue_client = previous
            return False
        except Exception as e:
            logger.error(f"Error initializing Hue client: {e}")
            self.hue_client = previous
            return False

    def wire_hue_client(self, hue_client: Optional[HueClient]) -> None:
        """Publish a Hue client to REST/Alexa and existing HomeKit accessories."""
        self.hue_client = hue_client
        if self.rest_api_server is not None:
            self.rest_api_server.set_hue_client(hue_client)
        if self.combined_bridge is not None and hue_client is not None:
            for accessory in self.combined_bridge.get_hue_accessories():
                if hasattr(accessory, "hue_client"):
                    accessory.hue_client = hue_client

    def _add_missing_hue_accessories(self, lights: List[dict]) -> List[str]:
        """Create Hue HomeKit accessories for lights not already on the bridge.

        Must run on the HAP event-loop thread when the driver is already running.
        """
        if not self.hue_client or not self.combined_bridge or not self.driver:
            return []

        existing_ids = {
            str(getattr(acc, "hue_light_id", ""))
            for acc in self.combined_bridge.get_hue_accessories()
        }
        existing_ids.discard("")

        added: List[str] = []
        for light in lights:
            light_id = str(light.get("id", "")).strip()
            light_name = str(light.get("name") or f"Hue {light_id}").strip()
            if not light_id or light_id in existing_ids:
                continue
            try:
                hue_accessory = HueLightbulb(
                    self.driver,
                    light_name,
                    light_id,
                    self.hue_client,
                    poll_interval=self.poll_interval,
                )
                self.combined_bridge.add_hue_accessory(hue_accessory)
                added.append(light_name)
                existing_ids.add(light_id)
                logger.info(
                    "Hue reconnect: added HomeKit accessory for light '%s' (ID: %s)",
                    light_name,
                    light_id,
                )
            except Exception as exc:
                logger.error(
                    "Hue reconnect: failed to add accessory for light '%s': %s",
                    light_name,
                    exc,
                )

        if added:
            try:
                # Persist AID map so controllers see stable identity after restart.
                if hasattr(self.driver, "persist") and callable(self.driver.persist):
                    self.driver.persist()
            except Exception as exc:
                logger.warning("Hue reconnect: could not persist HomeKit state: %s", exc)

        return added

    def ensure_hue_homekit_accessories(self) -> List[str]:
        """
        Discover Hue lights and add any missing HomeKit accessories.

        Safe to call from the background reconnect thread: HTTP discovery stays
        off-loop; accessory creation is scheduled onto the HAP event loop when
        it is already running.
        """
        if self.test_mode not in ("hue", "combined"):
            return []
        if not self.hue_client or not self.combined_bridge or not self.driver:
            return []

        lights = self.discover_hue_lights()
        if not lights:
            return []

        import asyncio

        loop = getattr(self.driver, "loop", None)
        loop_running = isinstance(loop, asyncio.AbstractEventLoop) and loop.is_running()
        if loop_running:
            done = threading.Event()
            box: dict = {"added": [], "error": None}

            def _on_loop() -> None:
                try:
                    box["added"] = self._add_missing_hue_accessories(lights)
                except Exception as exc:  # pragma: no cover - defensive
                    box["error"] = exc
                finally:
                    done.set()

            loop.call_soon_threadsafe(_on_loop)
            if not done.wait(timeout=45):
                logger.error("Hue reconnect: timed out adding accessories on HAP loop")
                return []
            if box["error"] is not None:
                logger.error("Hue reconnect: accessory add failed: %s", box["error"])
                return []
            return list(box["added"] or [])

        return self._add_missing_hue_accessories(lights)

    def reconcile_hue_connection(self) -> dict:
        """
        Probe Hue and recover client + accessories if needed.

        Called by the background reconnect manager. Thread-safe via lock.
        """
        if self.test_mode == "alexa" or self._shutdown_requested:
            return {"status": "skipped"}

        with self._hue_reconcile_lock:
            recovered = False
            previous_client = self.hue_client

            # 1) Ensure we have a live client
            if self.hue_client is None:
                if not self.initialize_hue_client():
                    return {"status": "client_unavailable", "recovered": False, "added": []}
                self.wire_hue_client(self.hue_client)
                recovered = True
                status = "client_recovered"
            else:
                try:
                    reachable = bool(self.hue_client.test_connection())
                except Exception as exc:
                    logger.warning("Hue reconnect: connection probe error: %s", exc)
                    reachable = False

                if not reachable:
                    logger.warning(
                        "Hue reconnect: bridge unreachable; attempting client rebuild"
                    )
                    if self.initialize_hue_client() and self.hue_client is not previous_client:
                        self.wire_hue_client(self.hue_client)
                        recovered = True
                        status = "client_rebuilt"
                    else:
                        # Keep previous best-effort client
                        if self.hue_client is None and previous_client is not None:
                            self.hue_client = previous_client
                        return {
                            "status": "unreachable",
                            "recovered": False,
                            "added": [],
                        }
                else:
                    status = "ok"

            # 2) Attach any missing HomeKit light accessories
            added = self.ensure_hue_homekit_accessories()
            if added:
                recovered = True
                if status == "ok":
                    status = "accessories_added"

            return {
                "status": status,
                "recovered": recovered,
                "added": added,
                "hue_accessory_count": (
                    len(self.combined_bridge.get_hue_accessories())
                    if self.combined_bridge
                    else 0
                ),
            }
    
    def initialize_tuya_client(self) -> bool:
        """
        Initialize the Tuya IoT API client.
        Config is loaded from config/tuya_config.json if it exists,
        otherwise skipped (non-fatal).
        """
        try:
            import os
            tuya_config_path = os.path.join(os.path.dirname(__file__), "config", "tuya_config.json")
            if not os.path.exists(tuya_config_path):
                logger.info("No Tuya configuration found (config/tuya_config.json) - Tuya control disabled")
                self.tuya_client = None
                return True

            with open(tuya_config_path) as f:
                import json
                cfg = json.load(f)
            self.tuya_config = cfg

            access_id = cfg.get("access_id") or os.environ.get("TUYA_ACCESS_ID")
            access_secret = cfg.get("access_secret") or os.environ.get("TUYA_ACCESS_SECRET")
            data_center = cfg.get("data_center", "western_america")

            if not access_id or not access_secret:
                logger.warning("Tuya config incomplete - missing access_id or access_secret")
                self.tuya_client = None
                return True

            self.tuya_client = TuyaClient(access_id, access_secret, data_center)
            logger.info("Tuya client initialized successfully")
            return True

        except Exception as e:
            logger.error(f"Error initializing Tuya client: {e}")
            self.tuya_client = None
            return True  # non-fatal

    def initialize_alexa_device_manager(self) -> bool:
        """
        Initialize the Alexa device manager.
        
        Returns:
            True if successful, False otherwise
        """
        if self.test_mode == 'hue':
            logger.info("Skipping Alexa device manager initialization (Hue-only mode)")
            return True
            
        try:
            logger.info("Initializing Alexa device manager...")
            
            # Use mock MP3 player on macOS for testing, unless --no-mock-audio is specified
            force_mock = sys.platform == 'darwin' and not self.no_mock_audio
            
            self.alexa_device_manager = AlexaDeviceManager(
                config_manager=self.config_manager,
                mp3_directory=self.mp3_directory,
                force_mock_player=force_mock,
                tuya_client=getattr(self, 'tuya_client', None),
            )
            
            logger.info("Alexa device manager initialized successfully")
            return True
            
        except Exception as e:
            logger.error(f"Error initializing Alexa device manager: {e}")
            return False
    
    def discover_hue_lights(self) -> List[dict]:
        """
        Discover Hue lights from the bridge.
        
        Returns:
            List of light dictionaries
        """
        if self.test_mode == 'alexa' or not self.hue_client:
            return []
            
        try:
            logger.info("Discovering Hue lights...")
            lights = self.hue_client.get_lights()
            
            if not lights:
                logger.warning("No Hue lights found")
                return []
            
            logger.info(f"Found {len(lights)} Hue lights:")
            for light in lights:
                status = "reachable" if light.get("reachable", True) else "unreachable"
                logger.info(f"  - {light['name']} (ID: {light['id']}) - {status}")
            
            return lights
            
        except Exception as e:
            logger.error(f"Error discovering lights: {e}")
            return []
    
    def initialize_homekit_driver(self) -> bool:
        """
        Initialize HomeKit AccessoryDriver.
        
        Returns:
            True if successful, False otherwise
        """
        try:
            logger.info("Initializing HomeKit AccessoryDriver...")
            
            # Try the requested port first
            port_to_use = self.homekit_port
            max_attempts = 5
            
            for attempt in range(max_attempts):
                try:
                    # Create AccessoryDriver
                    self.driver = AccessoryDriver(
                        port=port_to_use,
                        persist_file=HAP_CONFIG_PATH
                    )
                    logger.info(f"HomeKit driver initialized on port {port_to_use}")
                    self.homekit_port = port_to_use  # Update the actual port used
                    return True
                    
                except OSError as e:
                    if "address already in use" in str(e).lower():
                        logger.warning(f"Port {port_to_use} is in use, trying {port_to_use + 1}")
                        port_to_use += 1
                        continue
                    else:
                        raise e
            
            logger.error(f"Could not find available port after {max_attempts} attempts")
            return False
            
        except Exception as e:
            logger.error(f"Error initializing HomeKit driver: {e}")
            return False
    
    def create_combined_bridge(self) -> bool:
        """
        Create the combined HomeKit bridge and add accessories.
        
        Returns:
            True if successful, False otherwise
        """
        try:
            logger.info("Creating combined HomeKit bridge...")
            
            # Create the combined bridge
            self.combined_bridge = CombinedBridge(
                self.driver, 
                display_name="MiLumo Home Bridge"
            )
            
            # Add Hue light accessories
            if self.test_mode in ['hue', 'combined'] and self.hue_client:
                hue_lights = self.discover_hue_lights()
                for light in hue_lights:
                    try:
                        hue_accessory = HueLightbulb(
                            self.driver,
                            light['name'],
                            light['id'],
                            self.hue_client,
                            poll_interval=self.poll_interval
                        )
                        self.combined_bridge.add_hue_accessory(hue_accessory)
                        
                    except Exception as e:
                        logger.error(f"Error creating Hue accessory for light '{light['name']}': {e}")
            
            # Add Alexa device accessories
            if self.test_mode in ['alexa', 'combined'] and self.alexa_device_manager:
                alexa_devices = self.alexa_device_manager.get_devices()
                logger.info(f"🔧 Bridge Setup: Found {len(alexa_devices)} Alexa devices to add to HomeKit")
                
                successful_devices = 0
                failed_devices = 0
                
                for device in alexa_devices:
                    try:
                        logger.info(f"🔧 Bridge Setup: Processing device '{device.name}' ({device.type})")
                        
                        alexa_accessory = create_alexa_accessory(
                            self.driver,
                            device,
                            self.alexa_device_manager
                        )
                        
                        if alexa_accessory:
                            self.combined_bridge.add_alexa_accessory(alexa_accessory)
                            successful_devices += 1
                            logger.info(f"✅ Bridge Setup: Successfully added '{device.name}' to HomeKit bridge")
                            logger.info(f"🎙️ Siri: '{device.name}' is now registered and should appear in Home app")
                        else:
                            failed_devices += 1
                            logger.error(f"❌ Bridge Setup: Failed to create accessory for '{device.name}'")
                            logger.error(f"🚫 Siri: '{device.name}' will NOT appear in Home app or be accessible via Siri")
                        
                    except Exception as e:
                        failed_devices += 1
                        logger.error(f"❌ Bridge Setup: Error creating Alexa accessory for device '{device.name}': {e}")
                        logger.error(f"🚫 Siri: '{device.name}' will NOT appear in Home app due to setup error")
                
                logger.info(f"📊 Bridge Setup Summary: {successful_devices} devices added successfully, {failed_devices} failed")
                if failed_devices > 0:
                    logger.warning(f"⚠️ Siri Integration: {failed_devices} devices will be missing from Home app and Siri")
            
            # Add the bridge to the driver
            self.driver.add_accessory(accessory=self.combined_bridge)
            
            # Display bridge status
            status = self.combined_bridge.get_bridge_status()
            logger.info(f"Combined bridge created: {status['total_accessories']} total accessories")
            logger.info(f"  - Hue lights: {status['accessory_counts']['hue']}")
            logger.info(f"  - Alexa devices: {status['accessory_counts']['alexa']}")
            
            return True
            
        except Exception as e:
            logger.error(f"Error creating combined bridge: {e}")
            return False
    
    def initialize_rest_api_server(self) -> bool:
        """
        Initialize the REST API server.
        
        Returns:
            True if successful, False otherwise
        """
        if not self.alexa_device_manager and not self.hue_client:
            logger.info("Skipping REST API server initialization (no device managers available)")
            return True
        
        try:
            logger.info(f"Initializing REST API server on port {self.api_port}...")
            
            self.rest_api_server = RestAPIServer(
                alexa_device_manager=self.alexa_device_manager,
                hue_client=self.hue_client,
                port=self.api_port,
                host=os.environ.get('MILUMO_API_HOST', '127.0.0.1'),
                notification_manager=self.notification_manager,
                alexa_tts_manager=self.alexa_tts_manager,
                tuya_client=getattr(self, 'tuya_client', None),
                audit_log=self.audit_log,
            )
            
            logger.info("REST API server initialized successfully")
            return True
            
        except Exception as e:
            logger.error(f"Error initializing REST API server: {e}")
            return False
    
    def initialize_notification_manager(self) -> bool:
        try:
            logger.info("Initializing notification manager...")
            self.notification_manager = NotificationManager(
                config_path=Path(CONFIG_DIR) / "notifications.json",
                audit_log=self.audit_log,
            )
            if self.notification_manager.is_enabled():
                logger.info("Notification manager enabled (ntfy: %s)",
                           self.notification_manager.config.get("server_url"))
            else:
                logger.info("Notification manager loaded but disabled. Configure config/notifications.json to enable.")
            return True
        except Exception as e:
            logger.error(f"Error initializing notification manager: {e}")
            self.notification_manager = None
            return False

    def initialize_alexa_tts_manager(self) -> bool:
        try:
            logger.info("Initializing Alexa TTS manager...")
            self.alexa_tts_manager = AlexaTTSManager(
                config_path=Path(CONFIG_DIR) / "alexa_tts.json"
            )
            if self.alexa_tts_manager.is_available():
                logger.info("Alexa TTS manager enabled (device: %s)",
                           self.alexa_tts_manager.config.get("default_device"))
            else:
                logger.info("Alexa TTS manager loaded but unavailable. Configure config/alexa_tts.json and ensure Node.js is installed.")
            return True
        except Exception as e:
            logger.error(f"Error initializing Alexa TTS manager: {e}")
            self.alexa_tts_manager = None
            return False

    def initialize_tuya_event_monitor(self) -> bool:
        """Load configured Tuya automations; failures remain non-fatal."""
        if not getattr(self, "tuya_client", None):
            logger.info("Tuya event monitor disabled because Tuya is unavailable")
            return True
        try:
            monitor = TuyaEventMonitor(
                tuya_client=self.tuya_client,
                config_path=Path(CONFIG_DIR) / "automations.json",
                notification_manager=self.notification_manager,
                alexa_tts_manager=self.alexa_tts_manager,
            )
            self.tuya_event_monitor = monitor
            if monitor.automations:
                monitor.start()
            self._initialize_tuya_pulsar(cfg_path=Path(CONFIG_DIR) / "tuya_config.json")
            return True
        except Exception as exc:
            logger.error("Error initializing Tuya event monitor: %s", exc)
            self.tuya_event_monitor = None
            return False

    def _initialize_tuya_pulsar(self, *, cfg_path: Path) -> None:
        """Start Tuya's durable event stream when explicitly enabled."""
        try:
            import json

            if not cfg_path.exists():
                return
            with cfg_path.open(encoding="utf-8") as handle:
                cfg = json.load(handle)
            enabled = cfg.get("pulsar_enabled", os.environ.get("TUYA_PULSAR_ENABLED", "false"))
            if str(enabled).lower() not in {"1", "true", "yes", "on"}:
                logger.info("Tuya Pulsar consumer disabled")
                return
            access_id = cfg.get("access_id") or os.environ.get("TUYA_ACCESS_ID")
            access_secret = cfg.get("access_secret") or os.environ.get("TUYA_ACCESS_SECRET")
            if not access_id or not access_secret:
                logger.warning("Tuya Pulsar disabled: missing access credentials")
                return
            data_center = cfg.get("data_center", "western_america")
            server_url = cfg.get("pulsar_server_url") or os.environ.get(
                "TUYA_PULSAR_SERVER_URL",
                {
                    "china": "pulsar+ssl://mqe.tuyacn.com:7285/",
                    "central_europe": "pulsar+ssl://mqe.tuyaeu.com:7285/",
                    "western_europe": "pulsar+ssl://mqe.tuyaeu.com:7285/",
                    "india": "pulsar+ssl://mqe.tuyain.com:7285/",
                }.get(data_center, "pulsar+ssl://mqe.tuyaus.com:7285/"),
            )
            environment = cfg.get("pulsar_environment") or os.environ.get("TUYA_PULSAR_ENV", "event")
            subscription = cfg.get("pulsar_subscription") or os.environ.get(
                "TUYA_PULSAR_SUBSCRIPTION", "milumo-tuya-events"
            )
            if str(subscription).strip() == "milumo-tuya-events":
                subscription = f"{access_id}-sub"

            def handle_message(payload):
                biz_code = str(payload.get("bizCode", ""))
                if biz_code == "devicePropertyMessage":
                    biz_data = payload.get("bizData")
                    if not isinstance(biz_data, dict):
                        return
                    device_id = str(biz_data.get("devId", "")).strip()
                    status = biz_data.get("properties")
                elif biz_code == "device" and payload.get("eventType") == "dp_report":
                    data = payload.get("data")
                    if not isinstance(data, dict):
                        return
                    device_id = str(data.get("devId", "")).strip()
                    status = data.get("status")
                else:
                    return
                if not device_id or not isinstance(status, list):
                    return
                triggered = self.tuya_event_monitor.handle_status_report(device_id, status) if self.tuya_event_monitor else 0
                self.audit_log.record(
                    "tuya_dp_report",
                    device_id=device_id,
                    datapoints=[item.get("code") for item in status if isinstance(item, dict)],
                    triggered=triggered,
                )

            consumer = TuyaPulsarConsumer(
                access_id=str(access_id),
                access_secret=str(access_secret),
                server_url=str(server_url),
                environment=str(environment),
                subscription_name=str(subscription),
                on_message=handle_message,
            )
            if consumer.start():
                self.tuya_pulsar_consumer = consumer
                logger.info("Tuya Pulsar event consumer started")
        except Exception:
            logger.exception("Failed to initialize Tuya Pulsar consumer")

    def display_startup_info(self) -> None:
        """Display startup information including QR code."""
        try:
            logger.info("============================================================")
            logger.info("           MiLumoHomeKit Bridge Started")
            logger.info("============================================================")
            logger.info(f"Mode: {self.test_mode}")
            logger.info(f"HomeKit Port: {self.homekit_port}")
            
            if self.rest_api_server and self.rest_api_server.is_running():
                logger.info(f"REST API: http://127.0.0.1:{self.api_port}")

            if self.notification_manager and self.notification_manager.is_enabled():
                logger.info("Notifications: Enabled (ntfy)")

            if self.alexa_tts_manager and self.alexa_tts_manager.is_available():
                logger.info("Alexa TTS: Enabled")

            if self.test_mode in ['hue', 'combined']:
                if self.hue_client:
                    logger.info("Hue Bridge: Connected")
                else:
                    logger.warning(
                        "Hue Bridge: UNAVAILABLE (degraded mode — Alexa/API still running; "
                        "background reconnect enabled)"
                    )
            
            if self.combined_bridge:
                status = self.combined_bridge.get_bridge_status()
                logger.info(f"Total Accessories: {status['total_accessories']}")
                
                if status['hue_accessories']:
                    logger.info(f"Hue Lights: {', '.join(status['hue_accessories'])}")
                elif self.test_mode in ['hue', 'combined'] and not self.hue_client:
                    logger.info("Hue Lights: none (bridge offline at startup)")
                
                if status['alexa_accessories']:
                    logger.info(f"Alexa Devices: {', '.join(status['alexa_accessories'])}")
            
            # Display QR code and setup info
            logger.info("============================================================")
            logger.info("HomeKit Setup Information:")
            logger.info("============================================================")
            
            if self.driver and hasattr(self.driver, 'state') and hasattr(self.driver.state, 'pincode'):
                pincode = self.driver.state.pincode
                logger.info(f"Setup Code: {pincode}")
                logger.info("Scan this QR code with your iPhone's Home app:")
                
                try:
                    # Try to generate QR code
                    import pyqrcode
                    setup_uri = self.driver.state.setup_uri
                    qr = pyqrcode.create(setup_uri)
                    logger.info(qr.terminal(quiet_zone=1))
                except Exception as e:
                    logger.warning(f"QR code generation failed: {e}")
                    logger.info("Use the setup code above instead")
            
            logger.info("============================================================")
            logger.info("Bridge is now running...")
            logger.info("Press Ctrl+C to stop (press twice to force exit)")
            
        except Exception as e:
            logger.error(f"Error displaying startup info: {e}")
    
    def run(self) -> int:
        """
        Run the bridge application.
        
        Returns:
            Exit code (0 for success, non-zero for error)
        """
        try:
            # Initialize components
            if not self.initialize_config_manager():
                return 1

            if not self.initialize_tuya_client():
                logger.warning("Tuya client failed to initialize, continuing...")

            if not self.initialize_hue_client():
                if self._hue_is_required():
                    logger.error("Failed to initialize Hue client in hue-only mode")
                    return 1
                logger.warning(
                    "Hue bridge unavailable at startup — continuing without Hue lights. "
                    "Alexa Smart Home skill, TTS, Tuya, REST API, and non-Hue HomeKit "
                    "devices remain available. Background Hue reconnect will attach "
                    "lights when the bridge recovers."
                )
            
            if not self.initialize_alexa_device_manager():
                if self.test_mode in ['alexa', 'combined']:
                    logger.error("Failed to initialize Alexa device manager in mode requiring Alexa support")
                    return 1
            
            if not self.initialize_homekit_driver():
                return 1
            
            if not self.create_combined_bridge():
                return 1
            
            if not self.initialize_notification_manager():
                logger.warning("Notification manager failed to initialize, continuing...")

            if not self.initialize_alexa_tts_manager():
                logger.warning("Alexa TTS manager failed to initialize, continuing...")

            if not self.initialize_tuya_event_monitor():
                logger.warning("Tuya event monitor failed to initialize, continuing...")

            if not self.initialize_rest_api_server():
                if self.test_mode in ['alexa', 'combined']:
                    logger.error("Failed to initialize REST API server in mode requiring API support")
                    return 1
            
            # Start the REST API server
            if self.rest_api_server:
                logger.info("Starting REST API server...")
                self.rest_api_server.bridge_ref = self
                self.rest_api_server.start()

                # Connection health watchdog (ntfy alerts + /connections)
                def _notify(message, title=None, priority=None, tags=None, click_url=None):
                    if not self.notification_manager:
                        return False
                    return self.notification_manager.send(
                        message,
                        title=title,
                        priority=priority,
                        tags=tags,
                        click_url=click_url,
                        source="connection_health_watchdog",
                    )

                self.connection_health = ConnectionHealthService(
                    snapshot_provider=self.rest_api_server.build_connections_snapshot,
                    notification_sender=_notify if self.notification_manager else None,
                )
                self.rest_api_server.attach_connection_health(self.connection_health)
                self.connection_health.start()
            
            # Display startup information
            self.display_startup_info()

            # Background Hue recovery must start BEFORE driver.start(): HAP's
            # AccessoryDriver.start() blocks forever on the event loop.
            if self.test_mode in ("hue", "combined"):
                self.hue_reconnect_manager = HueReconnectManager(
                    self.reconcile_hue_connection
                )
                self.hue_reconnect_manager.start()
            
            # Start the HomeKit driver (blocking until stop/signal)
            logger.info("Starting HomeKit AccessoryDriver...")
            self.driver.start()
            
            # Reached after driver.stop() (signal/shutdown path)
            while not self._shutdown_requested:
                time.sleep(1)
            
            return 0
            
        except KeyboardInterrupt:
            logger.info("Received keyboard interrupt")
            return 0
        except Exception as e:
            logger.error(f"Fatal error in main loop: {e}")
            return 1
        finally:
            self.shutdown()
    
    def shutdown(self) -> None:
        """Shutdown the bridge and cleanup resources."""
        if getattr(self, "_shutdown_complete", False):
            return
        self._shutdown_complete = True
        
        logger.info("Shutting down MiLumoHomeKit bridge...")
        
        try:
            # Stop background workers first so they cannot re-wire during teardown
            if self.connection_health:
                self.connection_health.stop()
                self.connection_health = None
            if getattr(self, "tuya_event_monitor", None):
                self.tuya_event_monitor.stop()
                self.tuya_event_monitor = None
            if getattr(self, "tuya_pulsar_consumer", None):
                self.tuya_pulsar_consumer.stop()
                self.tuya_pulsar_consumer = None
            if self.hue_reconnect_manager:
                self.hue_reconnect_manager.stop()
                self.hue_reconnect_manager = None

            # Stop the REST API server
            if self.rest_api_server:
                self.rest_api_server.stop()
            
            # Stop the combined bridge
            if self.combined_bridge:
                self.combined_bridge.stop()
            
            # Stop the HomeKit driver
            if self.driver:
                logger.info("Stopping HomeKit driver...")
                self.driver.stop()
            
            # Shutdown Alexa device manager
            if self.alexa_device_manager:
                self.alexa_device_manager.shutdown()
            
            # Cleanup Hue client
            if self.hue_client:
                pass
            
            logger.info("Shutdown complete")
            
        except Exception as e:
            logger.error(f"Error during shutdown: {e}")

def parse_arguments():
    """Parse command line arguments."""
    parser = argparse.ArgumentParser(
        description="MiLumoHomeKit Bridge - Exposes Hue lights and Alexa devices as HomeKit accessories",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  %(prog)s                                    # Auto-discover Hue Bridge (combined mode)
  %(prog)s --bridge-ip 192.168.1.100         # Use specific Hue Bridge IP
  %(prog)s --port 51827 --poll-interval 15   # Custom HomeKit port and polling
  %(prog)s --test-mode alexa --debug          # Test only Alexa devices
  %(prog)s --test-mode hue                    # Test only Hue lights
  %(prog)s --debug                            # Enable debug logging
        """
    )
    
    parser.add_argument(
        '--bridge-ip', '--hue-ip',
        type=str,
        help='IP address of the Hue Bridge (skips auto-discovery)'
    )
    
    parser.add_argument(
        '--port',
        type=int,
        default=HOMEKIT_PORT,
        help=f'HomeKit server port (default: {HOMEKIT_PORT})'
    )
    
    parser.add_argument(
        '--poll-interval',
        type=int,
        default=POLL_INTERVAL,
        help=f'State polling interval in seconds (default: {POLL_INTERVAL})'
    )
    
    parser.add_argument(
        '--debug',
        action='store_true',
        help='Enable debug logging'
    )
    
    parser.add_argument(
        '--test-mode',
        type=str,
        choices=['alexa', 'hue', 'combined'],
        default='combined',
        help='Test mode: alexa (Alexa devices only), hue (Hue lights only), combined (both) (default: combined)'
    )
    
    parser.add_argument(
        '--mp3-directory',
        type=str,
        help='Directory containing MP3 voice command files (default: media/mp3s)'
    )
    
    parser.add_argument(
        '--api-port',
        type=int,
        default=8080,
        help='REST API server port (default: 8080)'
    )
    
    parser.add_argument(
        '--reset-pairing',
        action='store_true',
        help='Reset HomeKit pairing state (allows new devices to pair)'
    )
    
    parser.add_argument(
        '--no-mock-audio',
        action='store_true',
        help='Use real audio playback instead of mock player in test mode'
    )
    
    parser.add_argument(
        '--no-audio-env-setup',
        action='store_true',
        help='Skip automatic audio environment variable registration (for systemd service mode)'
    )
    
    parser.add_argument(
        '--version',
        action='version',
        version='%(prog)s 2.0.0'
    )
    
    return parser.parse_args()

def main() -> int:
    """Main entry point."""
    try:
        # Parse command line arguments
        args = parse_arguments()
        
        # Configure logging level based on arguments
        if args.debug:
            logging.getLogger().setLevel(logging.DEBUG)
            logging.getLogger('config_manager').setLevel(logging.DEBUG)
            logging.getLogger('alexa_device_manager').setLevel(logging.DEBUG)
            logging.getLogger('mp3_player').setLevel(logging.DEBUG)
            logging.getLogger('alexa_accessory').setLevel(logging.DEBUG)
            logging.getLogger('combined_bridge').setLevel(logging.DEBUG)
            logging.getLogger('hue_client').setLevel(logging.DEBUG)
            logging.getLogger('hue_light_accessory').setLevel(logging.DEBUG)
        
        # Check system dependencies
        try:
            import pyhap
            import requests
        except ImportError as e:
            print(f"Missing required dependency: {e}")
            print("Please install dependencies with: uv add HAP-python requests")
            return 1
        
        # Setup audio environment variables (automatically register if missing)
        auto_register_audio = not args.no_audio_env_setup
        setup_audio_environment(auto_register=auto_register_audio)
        
        # Validate arguments
        if args.poll_interval < 1:
            print("Error: Poll interval must be at least 1 second")
            return 1
        
        if args.port < 1 or args.port > 65535:
            print("Error: Port must be between 1 and 65535")
            return 1
        
        if args.api_port < 1 or args.api_port > 65535:
            print("Error: API port must be between 1 and 65535")
            return 1
        
        # Handle reset pairing option
        if args.reset_pairing:
            print("Resetting HomeKit pairing state...")
            if os.path.exists(HAP_CONFIG_PATH):
                os.remove(HAP_CONFIG_PATH)
                print("Pairing state reset successfully")
            else:
                print("No pairing state found to reset")
            print("You can now pair new devices with the bridge")
            return 0
        
        # Display startup information
        print(f"Starting MiLumoHomeKit Bridge v2.0.0")
        print(f"Mode: {args.test_mode}")
        if args.bridge_ip and args.test_mode in ['hue', 'combined']:
            print(f"Using Hue Bridge IP: {args.bridge_ip}")
        elif args.test_mode in ['hue', 'combined']:
            print("Auto-discovering Hue Bridge...")
        print(f"HomeKit port: {args.port}")
        if args.test_mode in ['hue', 'combined']:
            print(f"Poll interval: {args.poll_interval} seconds")
        if args.test_mode in ['alexa', 'combined']:
            print(f"MP3 directory: {args.mp3_directory or 'media/mp3s'}")
            print(f"API port: {args.api_port}")
        if args.debug:
            print("Debug logging enabled")
        print()
        
        # Create and run the bridge
        bridge = MiLumoHomeKitBridge(
            bridge_ip=args.bridge_ip,
            port=args.port,
            poll_interval=args.poll_interval,
            test_mode=args.test_mode,
            mp3_directory=args.mp3_directory,
            api_port=args.api_port,
            no_mock_audio=args.no_mock_audio
        )
        return bridge.run()
        
    except KeyboardInterrupt:
        print("\nInterrupted by user")
        return 1
    except Exception as e:
        print(f"Fatal error: {e}")
        return 1

if __name__ == "__main__":
    sys.exit(main())
