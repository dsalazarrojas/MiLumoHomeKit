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
        self.driver: Optional[AccessoryDriver] = None
        self.combined_bridge: Optional[CombinedBridge] = None
        self.rest_api_server: Optional[RestAPIServer] = None
        
        # State
        self._shutdown_requested = False
        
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
    
    def initialize_hue_client(self) -> bool:
        """
        Initialize and test Hue client connection.
        
        Returns:
            True if successful, False otherwise
        """
        if self.test_mode == 'alexa':
            logger.info("Skipping Hue client initialization (Alexa-only mode)")
            return True
            
        try:
            logger.info("Initializing Hue client...")
            if self.bridge_ip:
                logger.info(f"Using provided Hue Bridge IP: {self.bridge_ip}")
            
            self.hue_client = HueClient(bridge_ip=self.bridge_ip, config_file=HUE_CONFIG_PATH)
            
            # Test connection
            if self.hue_client.test_connection():
                logger.info("Hue client initialized and connection tested successfully")
                return True
            else:
                logger.error("Hue client connection test failed")
                return False
                
        except HueDiscoveryError as e:
            logger.error(f"Hue Bridge discovery failed: {e}")
            logger.error("Please check your network connection and ensure the Hue Bridge is accessible")
            return False
        except HueAuthenticationError as e:
            logger.error(f"Hue authentication failed: {e}")
            logger.error("Please press the link button on your Hue Bridge and restart the application")
            return False
        except Exception as e:
            logger.error(f"Error initializing Hue client: {e}")
            return False
    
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
                force_mock_player=force_mock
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
                host='0.0.0.0'
            )
            
            logger.info("REST API server initialized successfully")
            return True
            
        except Exception as e:
            logger.error(f"Error initializing REST API server: {e}")
            return False
    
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
            
            if self.combined_bridge:
                status = self.combined_bridge.get_bridge_status()
                logger.info(f"Total Accessories: {status['total_accessories']}")
                
                if status['hue_accessories']:
                    logger.info(f"Hue Lights: {', '.join(status['hue_accessories'])}")
                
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
            
            if not self.initialize_hue_client():
                if self.test_mode in ['hue', 'combined']:
                    logger.error("Failed to initialize Hue client in mode requiring Hue support")
                    return 1
            
            if not self.initialize_alexa_device_manager():
                if self.test_mode in ['alexa', 'combined']:
                    logger.error("Failed to initialize Alexa device manager in mode requiring Alexa support")
                    return 1
            
            if not self.initialize_homekit_driver():
                return 1
            
            if not self.create_combined_bridge():
                return 1
            
            if not self.initialize_rest_api_server():
                if self.test_mode in ['alexa', 'combined']:
                    logger.error("Failed to initialize REST API server in mode requiring API support")
                    return 1
            
            # Start the REST API server
            if self.rest_api_server:
                logger.info("Starting REST API server...")
                self.rest_api_server.start()
            
            # Display startup information
            self.display_startup_info()
            
            # Start the HomeKit driver
            logger.info("Starting HomeKit AccessoryDriver...")
            self.driver.start()
            
            # Main loop - keep running until shutdown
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
        if self._shutdown_requested:
            return  # Already shutting down
        
        logger.info("Shutting down MiLumoHomeKit bridge...")
        
        try:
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
                # HueClient doesn't have explicit shutdown, but we can clean up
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
