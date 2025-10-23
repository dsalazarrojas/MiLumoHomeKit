#!/usr/bin/env python3
"""
Hue to HomeKit Bridge - Main Application

A HomeKit bridge that exposes Philips Hue lights as HomeKit accessories
using the hap-python library.
"""

import logging
import signal
import sys
import os
import time
import argparse
from typing import Optional

from pyhap.accessory_driver import AccessoryDriver

from hue_client import HueClient, HueClientError, HueDiscoveryError, HueAuthenticationError
from hue_bridge_accessory import HueBridge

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

# Configuration
CONFIG_DIR = "./config"
HAP_CONFIG_PATH = os.path.join(CONFIG_DIR, "hap_config.json")
HUE_CONFIG_PATH = os.path.join(CONFIG_DIR, "hue_config.json")
HOMEKIT_PORT = 51826
POLL_INTERVAL = 10  # seconds


class HueHomeKitBridge:
    """Main application class for the Hue to HomeKit bridge."""
    
    def __init__(self, bridge_ip: Optional[str] = None, port: int = HOMEKIT_PORT, 
                 poll_interval: int = POLL_INTERVAL):
        """
        Initialize the bridge application.
        
        Args:
            bridge_ip: Optional Hue Bridge IP address
            port: HomeKit server port
            poll_interval: State polling interval in seconds
        """
        self.bridge_ip = bridge_ip
        self.homekit_port = port
        self.poll_interval = poll_interval
        self.hue_client: Optional[HueClient] = None
        self.driver: Optional[AccessoryDriver] = None
        self.hue_bridge: Optional[HueBridge] = None
        self._shutdown_requested = False
        
        # Ensure config directory exists
        os.makedirs(CONFIG_DIR, exist_ok=True)
        
        # Setup signal handlers
        signal.signal(signal.SIGINT, self._signal_handler)
        signal.signal(signal.SIGTERM, self._signal_handler)
        signal.signal(signal.SIGQUIT, self._signal_handler)
    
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
    
    def initialize_hue_client(self) -> bool:
        """
        Initialize and test Hue client connection.
        
        Returns:
            True if successful, False otherwise
        """
        try:
            logger.info("Initializing Hue client...")
            if self.bridge_ip:
                logger.info(f"Using provided Hue Bridge IP: {self.bridge_ip}")
            self.hue_client = HueClient(bridge_ip=self.bridge_ip, config_file=HUE_CONFIG_PATH)
            
            # Test the connection
            if not self.hue_client.test_connection():
                logger.error("Failed to connect to Hue Bridge")
                return False
            
            logger.info("Hue client initialized successfully")
            return True
            
        except HueDiscoveryError as e:
            logger.error(f"Hue Bridge discovery failed: {e}")
            logger.error("Please ensure your Hue Bridge is connected to the network")
            return False
            
        except HueAuthenticationError as e:
            logger.error(f"Hue Bridge authentication failed: {e}")
            logger.error("Please try again and press the link button when prompted")
            return False
            
        except HueClientError as e:
            logger.error(f"Hue client error: {e}")
            return False
            
        except Exception as e:
            logger.error(f"Unexpected error initializing Hue client: {e}")
            return False
    
    def discover_lights(self) -> list:
        """
        Discover Hue lights.
        
        Returns:
            List of light information dictionaries
        """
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
                    # Create Bridge-type driver for multiple accessories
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
            logger.error(f"Failed to initialize HomeKit driver: {e}")
            if "address already in use" in str(e).lower():
                logger.error("Port conflict detected. Try:")
                logger.error(f"  1. Use different port: --port {self.homekit_port + 1}")
                logger.error("  2. Kill existing process: pkill -f 'main.py'")
                logger.error("  3. Find what's using port: lsof -i :51826")
            return False
    
    def create_bridge(self, lights: list) -> bool:
        """
        Create HomeKit bridge with Hue lights.
        
        Args:
            lights: List of light information dictionaries
            
        Returns:
            True if successful, False otherwise
        """
        try:
            logger.info("Creating HomeKit bridge with Hue lights...")
            
            # Filter out unreachable lights
            reachable_lights = [light for light in lights if light.get("reachable", True)]
            
            if not reachable_lights:
                logger.error("No reachable lights found")
                return False
            
            # Create the bridge with all lights
            self.hue_bridge = HueBridge(
                driver=self.driver,
                hue_client=self.hue_client,
                lights=reachable_lights,
                poll_interval=self.poll_interval
            )
            
            # Add the bridge to the driver (this is the main accessory)
            self.driver.add_accessory(self.hue_bridge)
            
            light_count = self.hue_bridge.get_light_count()
            if light_count == 0:
                logger.error("No light accessories were created in bridge")
                return False
            
            logger.info(f"Created HomeKit bridge with {light_count} light accessories")
            return True
            
        except Exception as e:
            logger.error(f"Error creating bridge: {e}")
            return False
    
    def start_bridge(self) -> None:
        """Start the HomeKit bridge."""
        try:
            logger.info("Starting Hue to HomeKit bridge...")
            
            # Display pairing information
            logger.info("=" * 60)
            logger.info("HOMEKIT PAIRING INFORMATION")
            logger.info("=" * 60)
            logger.info("This bridge contains ALL your Hue lights as individual accessories.")
            logger.info("To add this bridge to your Home app:")
            logger.info("1. Open the Home app on your iOS device")
            logger.info("2. Tap the + icon (Add Accessory)")
            logger.info("3. Choose 'More options...'")
            logger.info("4. Select 'My Accessory Isn't Shown Here'")
            logger.info("5. Select this bridge when it appears")
            logger.info("6. Enter the NUMERIC setup code below (ignore any letter codes):")
            logger.info("")
            # Get the proper HomeKit setup code (8-digit numeric format)
            if hasattr(self.driver.state, 'setup_id'):
                logger.info(f"Setup Code (8-digit): {self.driver.state.setup_id}")
            if hasattr(self.driver.state, 'pincode'):
                logger.info(f"HomeKit PIN Code: {self.driver.state.pincode}")
            logger.info("")
            logger.info("QR Code:")
            try:
                # Try HAP-python's built-in QR code method first
                if hasattr(self.driver, 'print_qr_code'):
                    self.driver.print_qr_code()
                    logger.info("")
                    logger.info("Scan this QR code with your Home app to add the bridge!")
                else:
                    # Manual QR code generation
                    try:
                        import qrcode
                        
                        # Get setup information directly from driver
                        setup_id = getattr(self.driver.state, 'setup_id', None)
                        pincode = getattr(self.driver.state, 'pincode', None)
                        
                        # Convert bytes to string if needed
                        if isinstance(pincode, bytes):
                            pincode = pincode.decode('utf-8')
                        if isinstance(setup_id, bytes):
                            setup_id = setup_id.decode('utf-8')
                        
                        logger.info(f"Setup ID: {setup_id}, PIN: {pincode}")
                        
                        if setup_id and pincode:
                            # Create HomeKit setup URI
                            # Format: X-HM://00{setup_id}{pincode_without_dashes}{category}
                            clean_pincode = pincode.replace('-', '')
                            setup_uri = f"X-HM://00{setup_id}{clean_pincode}02"  # 02 = Bridge category
                            
                            logger.info(f"Setup URI: {setup_uri}")
                            
                            # Generate QR code
                            qr = qrcode.QRCode(version=1, box_size=1, border=1)
                            qr.add_data(setup_uri)
                            qr.make(fit=True)
                            qr.print_ascii(invert=True)
                            logger.info("")
                            logger.info("Scan this QR code with your Home app to add the bridge!")
                        else:
                            logger.info("Cannot generate QR code - missing setup information")
                            logger.info("Use the setup code above instead")
                            
                    except ImportError:
                        logger.info("QR code package not available")
                        logger.info("Install with: pip install qrcode")
                        logger.info("Use the setup code above instead")
                    except Exception as e:
                        logger.warning(f"QR code generation failed: {e}")
                        logger.info("Use the setup code above instead")
                        
            except Exception as e:
                logger.warning(f"Could not display QR code: {e}")
                logger.info("Use the setup code above instead")
            logger.info("=" * 60)
            
            # Start the driver
            logger.info("Bridge is now running...")
            logger.info("Press Ctrl+C to stop (press twice to force exit)")
            
            try:
                self.driver.start()
            except KeyboardInterrupt:
                logger.info("Received keyboard interrupt")
                raise
            
        except KeyboardInterrupt:
            logger.info("Received keyboard interrupt")
        except Exception as e:
            logger.error(f"Error starting bridge: {e}")
        finally:
            self.shutdown()
    
    def _get_setup_uri(self) -> Optional[str]:
        """Generate HomeKit setup URI for QR code."""
        try:
            if not self.driver or not hasattr(self.driver, 'state'):
                return None
                
            state = self.driver.state
            
            # Debug: Print all available state attributes
            logger.debug(f"Available state attributes: {dir(state)}")
            
            # Get required values from HAP-python state
            setup_id = getattr(state, 'setup_id', None)
            pincode = getattr(state, 'pincode', None) 
            category = getattr(state, 'category', 2)  # Bridge category
            config_num = getattr(state, 'config_version', 1)
            
            # Try alternative attribute names
            if not setup_id:
                setup_id = getattr(state, 'setup_code', None)
            if not pincode:
                pincode = getattr(state, 'pin', None)
                
            # Also check for mac and other identifiers
            if not setup_id:
                mac = getattr(state, 'mac', None)
                if mac:
                    # Convert MAC to setup ID format
                    setup_id = mac.replace(':', '').upper()[-8:]
                    
            logger.info(f"Setup values: setup_id={setup_id}, pincode={pincode}, category={category}")
            
            if not setup_id or not pincode:
                logger.info("Missing required values for QR code generation")
                return None
            
            # Clean pincode (remove dashes)
            clean_pincode = pincode.replace('-', '').replace(' ', '')
            
            # HomeKit setup URI format: X-HM://00{setupcode}{pincode}{category}{config}
            setup_uri = f"X-HM://00{setup_id}{clean_pincode}{category:02d}{config_num:02d}"
            
            logger.debug(f"Generated setup URI: {setup_uri}")
            return setup_uri
            
        except Exception as e:
            logger.debug(f"Error generating setup URI: {e}")
            return None
    
    def shutdown(self) -> None:
        """Gracefully shutdown the bridge."""        
        logger.info("Shutting down Hue to HomeKit bridge...")
        
        try:
            # Stop bridge polling first
            if self.hue_bridge:
                logger.info("Stopping bridge polling...")
                self.hue_bridge.stop_all_polling()
            
            # Stop HomeKit driver
            if self.driver:
                logger.info("Stopping HomeKit driver...")
                try:
                    self.driver.stop()
                except Exception as e:
                    logger.warning(f"Error stopping driver: {e}")
            
            logger.info("Shutdown complete")
            
        except Exception as e:
            logger.error(f"Error during shutdown: {e}")
        finally:
            # Ensure we exit
            logger.info("Exiting...")
            time.sleep(0.1)  # Brief pause for logs to flush
    
    def run(self) -> int:
        """
        Run the bridge application.
        
        Returns:
            Exit code (0 for success, 1 for error)
        """
        try:
            logger.info("Starting Hue to HomeKit Bridge")
            logger.info("=" * 50)
            
            # Initialize Hue client
            if not self.initialize_hue_client():
                logger.error("Failed to initialize Hue client")
                return 1
            
            # Discover lights
            lights = self.discover_lights()
            if not lights:
                logger.error("No Hue lights found. Please check your Hue Bridge setup.")
                return 1
            
            # Initialize HomeKit driver
            if not self.initialize_homekit_driver():
                logger.error("Failed to initialize HomeKit driver")
                return 1
            
            # Create bridge
            if not self.create_bridge(lights):
                logger.error("Failed to create HomeKit bridge")
                return 1
            
            # Start the bridge
            self.start_bridge()
            
            return 0
            
        except Exception as e:
            logger.error(f"Unexpected error: {e}", exc_info=True)
            return 1
        finally:
            self.shutdown()


def parse_arguments():
    """Parse command line arguments."""
    parser = argparse.ArgumentParser(
        description="Hue to HomeKit Bridge - Exposes Philips Hue lights as HomeKit accessories",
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
        '--version',
        action='version',
        version='%(prog)s 1.0.0'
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
        
        # Validate arguments
        if args.poll_interval < 1:
            print("Error: Poll interval must be at least 1 second")
            return 1
        
        if args.port < 1 or args.port > 65535:
            print("Error: Port must be between 1 and 65535")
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
        print(f"Starting Hue to HomeKit Bridge v1.0.0")
        if args.bridge_ip:
            print(f"Using Hue Bridge IP: {args.bridge_ip}")
        else:
            print("Auto-discovering Hue Bridge...")
        print(f"HomeKit port: {args.port}")
        print(f"Poll interval: {args.poll_interval} seconds")
        if args.debug:
            print("Debug logging enabled")
        print()
        
        # Create and run the bridge
        bridge = HueHomeKitBridge(
            bridge_ip=args.bridge_ip,
            port=args.port,
            poll_interval=args.poll_interval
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
