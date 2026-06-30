File: /mp3_player.py

"""
MP3 Player for MiLumoHomeKit
Handles audio playback for Alexa voice commands using omxplayer on Raspberry Pi.
"""

import os
import logging
import subprocess
import threading
import time
import queue
from typing import Optional, Dict, Any
from pathlib import Path

logger = logging.getLogger(__name__)

class MP3Player:
    """Manages MP3 playback for voice commands."""
    
    def __init__(self, audio_config: Optional[Dict[str, Any]] = None):
        """
        Initialize the MP3 player.
        
        Args:
            audio_config: Audio configuration dictionary
        """
        self.audio_config = audio_config or {}
        self.command_queue = queue.Queue()
        self.is_playing = False
        self.current_process = None
        self.player_thread = None
        self.stop_requested = False
        
        # Configuration
        self.volume_level = self.audio_config.get('volume_level', 80)
        self.timeout_seconds = self.audio_config.get('timeout_seconds', 30)
        self.output_device = self.audio_config.get('output_device', 'bluetooth')
        
        # Check for omxplayer availability
        self._check_omxplayer()
        
        # Start the player thread
        self._start_player_thread()
        
        logger.info(f"MP3Player initialized - Volume: {self.volume_level}%, Timeout: {self.timeout_seconds}s, Output: {self.output_device}")
    
    def _check_omxplayer(self) -> bool:
        """
        Check if omxplayer is available on the system.
        
        Returns:
            True if omxplayer is available, False otherwise
        """
        try:
            result = subprocess.run(['which', 'omxplayer'], 
                                  capture_output=True, text=True, timeout=5)
            if result.returncode == 0:
                logger.info(f"omxplayer found at: {result.stdout.strip()}")
                return True
            else:
                logger.warning("omxplayer not found. Audio playback may not work.")
                logger.warning("Install with: sudo apt-get install omxplayer")
                return False
        except Exception as e:
            logger.error(f"Error checking for omxplayer: {e}")
            return False
    
    def _start_player_thread(self) -> None:
        """Start the background thread for processing audio commands."""
        self.player_thread = threading.Thread(target=self._player_worker, daemon=True)
        self.player_thread.start()
        logger.debug("MP3 player thread started")
    
    def _player_worker(self) -> None:
        """Background worker thread that processes the command queue."""
        logger.debug("MP3 player worker thread started")
        
        while not self.stop_requested:
            try:
                # Wait for commands with timeout to allow periodic checks
                command_data = self.command_queue.get(timeout=1)
                
                if command_data is None:  # Shutdown signal
                    break
                
                file_path, volume = command_data
                self._play_mp3_blocking(file_path, volume)
                self.command_queue.task_done()
                
            except queue.Empty:
                continue
            except Exception as e:
                logger.error(f"Error in player worker: {e}")
                self.is_playing = False
        
        logger.debug("MP3 player worker thread stopped")
    
    def play_mp3(self, file_path: str, volume: Optional[int] = None) -> bool:
        """
        Queue an MP3 file for playback.
        
        Args:
            file_path: Path to the MP3 file
            volume: Volume level (0-100), uses default if None
            
        Returns:
            True if queued successfully, False otherwise
        """
        try:
            # Validate file exists
            if not os.path.exists(file_path):
                logger.error(f"MP3 file not found: {file_path}")
                return False
            
            # Use default volume if not specified
            if volume is None:
                volume = self.volume_level
            
            # Clamp volume to valid range
            volume = max(0, min(100, volume))
            
            # Queue the command
            self.command_queue.put((file_path, volume))
            logger.info(f"Queued MP3 for playback: {file_path} (volume: {volume}%)")
            
            return True
            
        except Exception as e:
            logger.error(f"Error queueing MP3 playback: {e}")
            return False
    
    def _play_mp3_blocking(self, file_path: str, volume: int) -> bool:
        """
        Play an MP3 file synchronously (blocking call).
        
        Args:
            file_path: Path to the MP3 file
            volume: Volume level (0-100)
            
        Returns:
            True if played successfully, False otherwise
        """
        try:
            self.is_playing = True
            logger.info(f"Playing MP3: {file_path}")
            
            # Build omxplayer command
            cmd = self._build_omxplayer_command(file_path, volume)
            
            # Start the process
            self.current_process = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL
            )
            
            # Wait for completion with timeout
            try:
                return_code = self.current_process.wait(timeout=self.timeout_seconds)
                
                if return_code == 0:
                    logger.info(f"Successfully played: {file_path}")
                    return True
                else:
                    logger.warning(f"omxplayer returned code {return_code} for: {file_path}")
                    return False
                    
            except subprocess.TimeoutExpired:
                logger.warning(f"MP3 playback timed out after {self.timeout_seconds}s: {file_path}")
                self._stop_current_playback()
                return False
                
        except Exception as e:
            logger.error(f"Error playing MP3 {file_path}: {e}")
            return False
        finally:
            self.is_playing = False
            self.current_process = None
    
    def _build_omxplayer_command(self, file_path: str, volume: int) -> list:
        """
        Build the omxplayer command with appropriate options.
        
        Args:
            file_path: Path to the MP3 file
            volume: Volume level (0-100)
            
        Returns:
            List of command arguments
        """
        cmd = ['omxplayer']
        
        # Output device selection
        if self.output_device == 'bluetooth':
            cmd.extend(['-o', 'alsa'])  # Use ALSA for Bluetooth
        elif self.output_device == 'hdmi':
            cmd.extend(['-o', 'hdmi'])
        elif self.output_device == 'local':
            cmd.extend(['-o', 'local'])
        else:
            cmd.extend(['-o', 'alsa'])  # Default to ALSA
        
        # Volume control (omxplayer uses millibel, convert from percentage)
        # 0% = -6000mB (essentially muted), 100% = 0mB (max)
        if volume <= 0:
            millibel = -6000
        else:
            # Linear mapping: 1-100% -> -4000mB to 0mB
            millibel = int(-4000 + (volume - 1) * (4000 / 99))
        
        cmd.extend(['--vol', str(millibel)])
        
        # No video output for audio files
        cmd.append('--no-osd')
        
        # Add the file path
        cmd.append(file_path)
        
        logger.debug(f"omxplayer command: {' '.join(cmd)}")
        return cmd
    
    def _stop_current_playback(self) -> None:
        """Stop the current playback if running."""
        if self.current_process and self.current_process.poll() is None:
            try:
                self.current_process.terminate()
                time.sleep(0.1)
                if self.current_process.poll() is None:
                    self.current_process.kill()
                logger.debug("Stopped current MP3 playback")
            except Exception as e:
                logger.error(f"Error stopping playback: {e}")
    
    def stop_all_playback(self) -> None:
        """Stop all current and queued playback."""
        logger.info("Stopping all MP3 playback")
        
        # Clear the queue
        while not self.command_queue.empty():
            try:
                self.command_queue.get_nowait()
                self.command_queue.task_done()
            except queue.Empty:
                break
        
        # Stop current playback
        self._stop_current_playback()
        
        self.is_playing = False
    
    def get_queue_size(self) -> int:
        """
        Get the number of commands in the queue.
        
        Returns:
            Number of queued commands
        """
        return self.command_queue.qsize()
    
    def is_busy(self) -> bool:
        """
        Check if the player is currently playing or has queued commands.
        
        Returns:
            True if busy, False if idle
        """
        return self.is_playing or not self.command_queue.empty()
    
    def get_status(self) -> Dict[str, Any]:
        """
        Get the current status of the MP3 player.
        
        Returns:
            Dictionary containing status information
        """
        return {
            'is_playing': self.is_playing,
            'queue_size': self.get_queue_size(),
            'is_busy': self.is_busy(),
            'volume_level': self.volume_level,
            'output_device': self.output_device,
            'timeout_seconds': self.timeout_seconds
        }
    
    def shutdown(self) -> None:
        """Shutdown the MP3 player and cleanup resources."""
        logger.info("Shutting down MP3 player")
        
        self.stop_requested = True
        self.stop_all_playback()
        
        # Signal the worker thread to stop
        self.command_queue.put(None)
        
        # Wait for worker thread to finish
        if self.player_thread and self.player_thread.is_alive():
            self.player_thread.join(timeout=2)
        
        logger.info("MP3 player shutdown complete")

class MockMP3Player(MP3Player):
    """Mock MP3 player for testing when omxplayer is not available."""
    
    def __init__(self, audio_config: Optional[Dict[str, Any]] = None):
        """Initialize mock player."""
        self.audio_config = audio_config or {}
        self.volume_level = self.audio_config.get('volume_level', 80)
        self.timeout_seconds = self.audio_config.get('timeout_seconds', 30)
        self.output_device = self.audio_config.get('output_device', 'bluetooth')
        self.is_playing = False
        self.command_queue = queue.Queue()
        
        logger.info("MockMP3Player initialized (omxplayer not available)")
    
    def _check_omxplayer(self) -> bool:
        """Mock check always returns False."""
        return False
    
    def _start_player_thread(self) -> None:
        """Mock thread start."""
        pass
    
    def play_mp3(self, file_path: str, volume: Optional[int] = None) -> bool:
        """Mock MP3 playback."""
        if not os.path.exists(file_path):
            logger.error(f"MP3 file not found: {file_path}")
            return False
        
        volume = volume or self.volume_level
        logger.info(f"MOCK: Playing MP3: {file_path} (volume: {volume}%)")
        return True
    
    def stop_all_playback(self) -> None:
        """Mock stop."""
        logger.info("MOCK: Stopping all MP3 playback")
        self.is_playing = False
    
    def get_queue_size(self) -> int:
        """Mock queue size."""
        return 0
    
    def is_busy(self) -> bool:
        """Mock busy state."""
        return False
    
    def shutdown(self) -> None:
        """Mock shutdown."""
        logger.info("MOCK: MP3 player shutdown")

def create_mp3_player(audio_config: Optional[Dict[str, Any]] = None, force_mock: bool = False) -> MP3Player:
    """
    Factory function to create an appropriate MP3 player instance.
    
    Args:
        audio_config: Audio configuration dictionary
        force_mock: Force use of mock player for testing
        
    Returns:
        MP3Player instance (real or mock)
    """
    if force_mock:
        return MockMP3Player(audio_config)
    
    # Check if we're on a system that likely has omxplayer
    try:
        result = subprocess.run(['which', 'omxplayer'], 
                              capture_output=True, text=True, timeout=5)
        if result.returncode == 0:
            return MP3Player(audio_config)
        else:
            logger.warning("omxplayer not found, using mock player")
            return MockMP3Player(audio_config)
    except Exception:
        logger.warning("Unable to check for omxplayer, using mock player")
        return MockMP3Player(audio_config)

==================================================
File: /main_backup.py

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


==================================================
File: /combined_bridge.py

"""
Combined HomeKit Bridge for MiLumoHomeKit
Unified bridge that manages both Hue lights and Alexa devices.
"""

import logging
from typing import List, Optional, TYPE_CHECKING

from pyhap.accessory import Bridge
from pyhap.const import CATEGORY_BRIDGE

if TYPE_CHECKING:
    from pyhap.accessory import Accessory

logger = logging.getLogger(__name__)

class CombinedBridge(Bridge):
    """Combined HomeKit bridge for Hue lights and Alexa devices."""
    
    category = CATEGORY_BRIDGE
    
    def __init__(self, driver, display_name: str = "Home Automation Bridge"):
        """
        Initialize the combined bridge.
        
        Args:
            driver: HAP driver instance
            display_name: Display name for the bridge
        """
        super().__init__(driver, display_name)
        
        # Track all managed accessories
        self.managed_accessories: List['Accessory'] = []
        self.hue_accessories: List['Accessory'] = []
        self.alexa_accessories: List['Accessory'] = []
        
        logger.info(f"Initialized Combined HomeKit Bridge: {display_name}")
    
    def add_hue_accessory(self, accessory: 'Accessory') -> None:
        """
        Add a Hue light accessory to the bridge.
        
        Args:
            accessory: Hue light accessory
        """
        try:
            self.add_accessory(accessory)
            self.hue_accessories.append(accessory)
            self.managed_accessories.append(accessory)
            
            logger.info(f"Added Hue accessory '{accessory.display_name}' to bridge")
            
        except Exception as e:
            logger.error(f"Error adding Hue accessory '{accessory.display_name}': {e}")
    
    def add_alexa_accessory(self, accessory: 'Accessory') -> None:
        """
        Add an Alexa device accessory to the bridge.
        
        Args:
            accessory: Alexa device accessory
        """
        try:
            self.add_accessory(accessory)
            self.alexa_accessories.append(accessory)
            self.managed_accessories.append(accessory)
            
            logger.info(f"Added Alexa accessory '{accessory.display_name}' to bridge")
            
        except Exception as e:
            logger.error(f"Error adding Alexa accessory '{accessory.display_name}': {e}")
    
    def add_accessory_to_bridge(self, accessory: 'Accessory', accessory_type: str = 'unknown') -> None:
        """
        Add any accessory to the bridge with type tracking.
        
        Args:
            accessory: Accessory to add
            accessory_type: Type of accessory ('hue', 'alexa', 'unknown')
        """
        try:
            if accessory_type == 'hue':
                self.add_hue_accessory(accessory)
            elif accessory_type == 'alexa':
                self.add_alexa_accessory(accessory)
            else:
                # Generic addition
                self.add_accessory(accessory)
                self.managed_accessories.append(accessory)
                logger.info(f"Added {accessory_type} accessory '{accessory.display_name}' to bridge")
                
        except Exception as e:
            logger.error(f"Error adding {accessory_type} accessory '{accessory.display_name}': {e}")
    
    def get_hue_accessories(self) -> List['Accessory']:
        """
        Get all Hue accessories managed by this bridge.
        
        Returns:
            List of Hue accessories
        """
        return self.hue_accessories.copy()
    
    def get_alexa_accessories(self) -> List['Accessory']:
        """
        Get all Alexa accessories managed by this bridge.
        
        Returns:
            List of Alexa accessories
        """
        return self.alexa_accessories.copy()
    
    def get_all_managed_accessories(self) -> List['Accessory']:
        """
        Get all accessories managed by this bridge.
        
        Returns:
            List of all managed accessories
        """
        return self.managed_accessories.copy()
    
    def get_accessory_count(self) -> dict:
        """
        Get count of accessories by type.
        
        Returns:
            Dictionary with accessory counts
        """
        return {
            'total': len(self.managed_accessories),
            'hue': len(self.hue_accessories),
            'alexa': len(self.alexa_accessories),
            'other': len(self.managed_accessories) - len(self.hue_accessories) - len(self.alexa_accessories)
        }
    
    def stop_all_polling(self) -> None:
        """Stop polling for all accessories that have a stop_polling method."""
        logger.info("Stopping polling for all managed accessories...")
        
        stopped_count = 0
        for accessory in self.managed_accessories:
            if hasattr(accessory, 'stop_polling') and callable(accessory.stop_polling):
                try:
                    accessory.stop_polling()
                    stopped_count += 1
                    logger.debug(f"Stopped polling for '{accessory.display_name}'")
                except Exception as e:
                    logger.warning(f"Error stopping polling for '{accessory.display_name}': {e}")
        
        logger.info(f"Stopped polling for {stopped_count} accessories")
    
    def stop_all_accessories(self) -> None:
        """Stop all managed accessories."""
        logger.info("Stopping all managed accessories...")
        
        stopped_count = 0
        for accessory in self.managed_accessories:
            if hasattr(accessory, 'stop') and callable(accessory.stop):
                try:
                    accessory.stop()
                    stopped_count += 1
                    logger.debug(f"Stopped accessory '{accessory.display_name}'")
                except Exception as e:
                    logger.warning(f"Error stopping accessory '{accessory.display_name}': {e}")
        
        logger.info(f"Stopped {stopped_count} accessories")
    
    def remove_accessory_by_name(self, display_name: str) -> bool:
        """
        Remove an accessory by its display name.
        
        Args:
            display_name: Display name of the accessory to remove
            
        Returns:
            True if removed successfully, False otherwise
        """
        try:
            # Find the accessory
            accessory_to_remove = None
            for accessory in self.managed_accessories:
                if accessory.display_name == display_name:
                    accessory_to_remove = accessory
                    break
            
            if not accessory_to_remove:
                logger.warning(f"Accessory '{display_name}' not found")
                return False
            
            # Stop the accessory if possible
            if hasattr(accessory_to_remove, 'stop') and callable(accessory_to_remove.stop):
                accessory_to_remove.stop()
            
            # Remove from tracking lists
            if accessory_to_remove in self.hue_accessories:
                self.hue_accessories.remove(accessory_to_remove)
            
            if accessory_to_remove in self.alexa_accessories:
                self.alexa_accessories.remove(accessory_to_remove)
            
            if accessory_to_remove in self.managed_accessories:
                self.managed_accessories.remove(accessory_to_remove)
            
            # Note: HAP-python doesn't provide a direct way to remove accessories
            # from a bridge at runtime. In practice, accessories would need to be
            # re-created by restarting the bridge application.
            
            logger.info(f"Removed accessory '{display_name}' from tracking")
            return True
            
        except Exception as e:
            logger.error(f"Error removing accessory '{display_name}': {e}")
            return False
    
    def get_bridge_status(self) -> dict:
        """
        Get comprehensive status of the bridge.
        
        Returns:
            Dictionary containing bridge status
        """
        accessory_counts = self.get_accessory_count()
        
        # Get accessory names by type
        hue_names = [acc.display_name for acc in self.hue_accessories]
        alexa_names = [acc.display_name for acc in self.alexa_accessories]
        
        return {
            'bridge_name': self.display_name,
            'accessory_counts': accessory_counts,
            'hue_accessories': hue_names,
            'alexa_accessories': alexa_names,
            'total_accessories': len(self.managed_accessories)
        }
    
    def stop(self):
        """Stop the bridge and all managed accessories."""
        logger.info(f"Stopping Combined Bridge: {self.display_name}")
        
        # Stop all polling first
        self.stop_all_polling()
        
        # Stop all accessories
        self.stop_all_accessories()
        
        # Clear tracking lists
        self.managed_accessories.clear()
        self.hue_accessories.clear()
        self.alexa_accessories.clear()
        
        # Call parent stop
        super().stop()
        
        logger.info(f"Combined Bridge '{self.display_name}' stopped successfully")

==================================================
File: /config_manager.py

"""
Configuration Manager for MiLumoHomeKit
Handles loading, saving, and validation of JSON configuration files.
"""

import json
import os
import logging
from pathlib import Path
from typing import Dict, Any, Optional
import tempfile
import shutil

logger = logging.getLogger(__name__)

class ConfigManager:
    """Manages configuration files for the HomeKit bridge."""
    
    def __init__(self, config_dir: str = "config"):
        """
        Initialize the configuration manager.
        
        Args:
            config_dir: Directory containing configuration files
        """
        self.config_dir = Path(config_dir)
        self.config_dir.mkdir(exist_ok=True)
        
        # Configuration file paths
        self.hue_config_path = self.config_dir / "hue_config.json"
        self.hap_config_path = self.config_dir / "hap_config.json"
        self.devices_config_path = self.config_dir / "devices.json"
        
        logger.info(f"ConfigManager initialized with directory: {self.config_dir}")
    
    def load_config(self, config_type: str) -> Dict[str, Any]:
        """
        Load configuration from a JSON file.
        
        Args:
            config_type: Type of config ('hue', 'hap', 'devices')
            
        Returns:
            Dictionary containing configuration data
            
        Raises:
            ValueError: If config_type is invalid
            FileNotFoundError: If config file doesn't exist
            json.JSONDecodeError: If JSON is invalid
        """
        config_files = {
            'hue': self.hue_config_path,
            'hap': self.hap_config_path,
            'devices': self.devices_config_path
        }
        
        if config_type not in config_files:
            raise ValueError(f"Invalid config type: {config_type}. Must be one of: {list(config_files.keys())}")
        
        config_path = config_files[config_type]
        
        if not config_path.exists():
            logger.warning(f"Configuration file not found: {config_path}")
            raise FileNotFoundError(f"Configuration file not found: {config_path}")
        
        try:
            with open(config_path, 'r', encoding='utf-8') as f:
                config = json.load(f)
            logger.info(f"Loaded {config_type} configuration from {config_path}")
            return config
        except json.JSONDecodeError as e:
            logger.error(f"Invalid JSON in {config_path}: {e}")
            raise
        except Exception as e:
            logger.error(f"Error loading configuration from {config_path}: {e}")
            raise
    
    def save_config(self, config_type: str, config_data: Dict[str, Any]) -> None:
        """
        Save configuration to a JSON file with atomic write.
        
        Args:
            config_type: Type of config ('hue', 'hap', 'devices')
            config_data: Configuration data to save
            
        Raises:
            ValueError: If config_type is invalid
            OSError: If file cannot be written
        """
        config_files = {
            'hue': self.hue_config_path,
            'hap': self.hap_config_path,
            'devices': self.devices_config_path
        }
        
        if config_type not in config_files:
            raise ValueError(f"Invalid config type: {config_type}. Must be one of: {list(config_files.keys())}")
        
        config_path = config_files[config_type]
        
        # Validate configuration before saving
        if config_type == 'devices':
            self._validate_devices_config(config_data)
        
        # Atomic write: write to temp file, then move
        try:
            with tempfile.NamedTemporaryFile(
                mode='w', 
                encoding='utf-8', 
                suffix='.json',
                dir=self.config_dir,
                delete=False
            ) as temp_file:
                json.dump(config_data, temp_file, indent=2, ensure_ascii=False)
                temp_file.flush()
                os.fsync(temp_file.fileno())
                temp_path = temp_file.name
            
            # Move temp file to final location
            shutil.move(temp_path, config_path)
            logger.info(f"Saved {config_type} configuration to {config_path}")
            
        except Exception as e:
            # Clean up temp file if it exists
            if 'temp_path' in locals() and os.path.exists(temp_path):
                try:
                    os.unlink(temp_path)
                except:
                    pass
            logger.error(f"Error saving configuration to {config_path}: {e}")
            raise
    
    def config_exists(self, config_type: str) -> bool:
        """
        Check if a configuration file exists.
        
        Args:
            config_type: Type of config ('hue', 'hap', 'devices')
            
        Returns:
            True if config file exists, False otherwise
        """
        config_files = {
            'hue': self.hue_config_path,
            'hap': self.hap_config_path,
            'devices': self.devices_config_path
        }
        
        if config_type not in config_files:
            return False
            
        return config_files[config_type].exists()
    
    def create_default_devices_config(self) -> Dict[str, Any]:
        """
        Create a default devices configuration.
        
        Returns:
            Default devices configuration dictionary
        """
        default_config = {
            "version": "1.0",
            "audio_config": {
                "output_device": "bluetooth",
                "volume_level": 80,
                "timeout_seconds": 30
            },
            "alexa_devices": [
                {
                    "name": "Angel",
                    "type": "light",
                    "commands": {
                        "on": "angel_on.mp3",
                        "off": "angel_off.mp3"
                    }
                },
                {
                    "name": "Samsung",
                    "type": "tv",
                    "commands": {
                        "on": "samsung_on.mp3",
                        "off": "samsung_off.mp3"
                    }
                }
            ]
        }
        
        logger.info("Created default devices configuration")
        return default_config
    
    def _validate_devices_config(self, config: Dict[str, Any]) -> None:
        """
        Validate devices configuration structure.
        
        Args:
            config: Configuration dictionary to validate
            
        Raises:
            ValueError: If configuration is invalid
        """
        required_fields = ['alexa_devices']
        
        for field in required_fields:
            if field not in config:
                raise ValueError(f"Missing required field in devices config: {field}")
        
        if not isinstance(config['alexa_devices'], list):
            raise ValueError("alexa_devices must be a list")
        
        # Validate each device
        for i, device in enumerate(config['alexa_devices']):
            if not isinstance(device, dict):
                raise ValueError(f"Device {i} must be a dictionary")
            
            device_required_fields = ['name', 'type', 'commands']
            for field in device_required_fields:
                if field not in device:
                    raise ValueError(f"Device {i} missing required field: {field}")
            
            if not isinstance(device['commands'], dict):
                raise ValueError(f"Device {i} commands must be a dictionary")
            
            # Validate device name is unique
            device_names = [d.get('name') for d in config['alexa_devices']]
            if len(device_names) != len(set(device_names)):
                raise ValueError("Device names must be unique")
        
        logger.debug("Devices configuration validation passed")
    
    def get_mp3_directory(self, config_data: Optional[Dict[str, Any]] = None) -> str:
        """
        Get the MP3 directory path from configuration or use default.
        
        Args:
            config_data: Optional devices configuration data
            
        Returns:
            Path to MP3 directory
        """
        if config_data and 'mp3_directory' in config_data:
            return config_data['mp3_directory']
        
        # Default to media/mp3s relative to project root
        return os.path.join(os.path.dirname(os.path.abspath(__file__)), "media", "mp3s")

==================================================
File: /hue_light_accessory.py

"""
HomeKit Lightbulb accessory for Philips Hue lights.
Provides HomeKit integration using hap-python.
"""

import logging
import asyncio
from typing import Optional

from pyhap.accessory import Accessory
from pyhap.const import CATEGORY_LIGHTBULB

from hue_client import HueClient

logger = logging.getLogger(__name__)


class HueLightbulb(Accessory):
    """
    Custom HomeKit Lightbulb accessory for a Philips Hue light.
    Provides On/Off functionality and state synchronization.
    """
    
    category = CATEGORY_LIGHTBULB
    
    def __init__(self, driver, display_name: str, hue_light_id: str, hue_client: HueClient, 
                 poll_interval: int = 10):
        """
        Initialize HueLightbulb accessory.
        
        Args:
            driver: HAP-python AccessoryDriver
            display_name: Name to display in HomeKit
            hue_light_id: Hue Bridge light ID
            hue_client: HueClient instance for communication
            poll_interval: Polling interval in seconds (default: 10)
        """
        super().__init__(driver, display_name)
        
        self.hue_light_id = hue_light_id
        self.hue_client = hue_client
        self.poll_interval = poll_interval
        self._stop_polling = False
        self._polling_task = None
        
        logger.info(f"Initializing HomeKit accessory for Hue light '{display_name}' (ID: {hue_light_id})")
        
        # Add the Lightbulb service
        serv_light = self.add_preload_service('Lightbulb')
        
        # Configure the 'On' characteristic with setter only (no getter to avoid async issues)
        self.char_on = serv_light.configure_char(
            'On',
            value=False,  # Initial state, will be updated by polling
            setter_callback=self._set_on
        )
        
        # Start polling task when driver starts
        self._schedule_polling()
    
    def _schedule_polling(self) -> None:
        """Schedule the polling task to start when the event loop is available."""
        def start_polling():
            if hasattr(self.driver, 'loop') and self.driver.loop:
                self._polling_task = self.driver.loop.create_task(self._poll_hue_state())
            else:
                # If loop not available yet, schedule for later
                self.driver.loop.call_later(1, start_polling)
        
        if hasattr(self.driver, 'loop') and self.driver.loop:
            start_polling()
        else:
            # Schedule to start when driver starts
            original_start = self.driver.start
            def patched_start(*args, **kwargs):
                result = original_start(*args, **kwargs)
                start_polling()
                return result
            self.driver.start = patched_start
    
    def _set_on(self, value: bool) -> None:
        """
        Callback when HomeKit requests to change the 'On' characteristic.
        
        Args:
            value: True to turn on, False to turn off
        """
        logger.info(f"HomeKit setting light '{self.display_name}' (ID: {self.hue_light_id}) to {value}")
        
        try:
            # Send command to Hue Bridge synchronously
            success = self.hue_client.set_light_state(self.hue_light_id, value)
            
            if success:
                logger.info(f"Successfully set Hue light {self.hue_light_id} to {value}")
                # Update characteristic immediately for responsive feedback
                self.char_on.set_value(value, should_notify=False)
            else:
                logger.error(f"Failed to set Hue light {self.hue_light_id} to {value}")
                # Revert to previous state if command failed
                current_state = self.hue_client.get_light_state(self.hue_light_id)
                if current_state is not None:
                    self.char_on.set_value(current_state, should_notify=False)
                
        except Exception as e:
            logger.error(f"Error setting Hue light {self.hue_light_id} to {value}: {e}")
            # Try to revert to actual state
            try:
                current_state = self.hue_client.get_light_state(self.hue_light_id)
                if current_state is not None:
                    self.char_on.set_value(current_state, should_notify=False)
            except:
                pass
    
    
    async def _update_from_hue_state(self) -> None:
        """Update HomeKit characteristic from current Hue state."""
        try:
            current_hue_state = await asyncio.to_thread(self.hue_client.get_light_state, self.hue_light_id)
            
            if current_hue_state is not None:
                # Only update if state has changed to avoid unnecessary notifications
                if self.char_on.value != current_hue_state:
                    self.char_on.set_value(current_hue_state)
                    logger.debug(f"Updated HomeKit state for '{self.display_name}' to {current_hue_state}")
            else:
                logger.warning(f"Could not get current state for Hue light {self.hue_light_id}")
                
        except Exception as e:
            logger.error(f"Error updating state from Hue for {self.display_name}: {e}")
    
    async def _poll_hue_state(self) -> None:
        """
        Periodically poll Hue Bridge for light state and update HomeKit.
        This ensures HomeKit stays synchronized with physical state changes.
        """
        logger.info(f"Starting state polling for '{self.display_name}' every {self.poll_interval} seconds")
        
        # Initial state update
        await self._update_from_hue_state()
        
        while not self._stop_polling:
            try:
                await asyncio.sleep(self.poll_interval)
                
                if not self._stop_polling:
                    await self._update_from_hue_state()
                    
            except asyncio.CancelledError:
                logger.info(f"Polling cancelled for '{self.display_name}'")
                break
            except Exception as e:
                logger.error(f"Error in polling loop for '{self.display_name}': {e}")
                # Continue polling even if individual poll fails
                await asyncio.sleep(5)  # Short delay before retrying
        
        logger.info(f"Stopped polling for '{self.display_name}'")
    
    def stop_polling(self) -> None:
        """Stop the polling task."""
        self._stop_polling = True
        if self._polling_task and not self._polling_task.done():
            self._polling_task.cancel()
            logger.info(f"Cancelled polling task for '{self.display_name}'")
            
            # Wait for the task to actually cancel to avoid warnings
            try:
                import asyncio
                loop = asyncio.get_event_loop()
                if loop.is_running():
                    # Schedule a callback to wait for cancellation
                    def _wait_for_cancel():
                        try:
                            # This will suppress the warning about unawaited coroutine
                            self._polling_task = None
                        except:
                            pass
                    loop.call_soon(_wait_for_cancel)
            except:
                pass
    
    def __del__(self):
        """Cleanup when accessory is destroyed."""
        self.stop_polling()


class HueLightbulbBridge:
    """
    Helper class to manage multiple HueLightbulb accessories.
    Provides convenient methods for creating and managing Hue light accessories.
    """
    
    def __init__(self, hue_client: HueClient, poll_interval: int = 10):
        """
        Initialize the bridge helper.
        
        Args:
            hue_client: HueClient instance
            poll_interval: Default polling interval for accessories
        """
        self.hue_client = hue_client
        self.poll_interval = poll_interval
        self.accessories = []
    
    def create_accessory(self, driver, light_info: dict) -> HueLightbulb:
        """
        Create a HueLightbulb accessory for a Hue light.
        
        Args:
            driver: HAP-python AccessoryDriver
            light_info: Dictionary with light information (id, name, state)
            
        Returns:
            HueLightbulb accessory instance
        """
        accessory = HueLightbulb(
            driver=driver,
            display_name=light_info['name'],
            hue_light_id=light_info['id'],
            hue_client=self.hue_client,
            poll_interval=self.poll_interval
        )
        
        self.accessories.append(accessory)
        logger.info(f"Created accessory for light '{light_info['name']}' (ID: {light_info['id']})")
        
        return accessory
    
    def stop_all_polling(self) -> None:
        """Stop polling for all managed accessories."""
        logger.info("Stopping polling for all accessories")
        for accessory in self.accessories:
            accessory.stop_polling()
    
    def get_accessory_count(self) -> int:
        """Get the number of managed accessories."""
        return len(self.accessories)

==================================================
File: /alexa_accessory.py

"""
Alexa HomeKit Accessories for MiLumoHomeKit
Custom HomeKit accessories that control Alexa devices via voice commands.
"""

import logging
from typing import Optional, TYPE_CHECKING

from pyhap.accessory import Accessory
from pyhap.const import CATEGORY_LIGHTBULB, CATEGORY_SWITCH, CATEGORY_TELEVISION
from pyhap.characteristic import CharacteristicError

if TYPE_CHECKING:
    from alexa_device_manager import AlexaDeviceManager, AlexaDevice

logger = logging.getLogger(__name__)

class AlexaAccessoryBase(Accessory):
    """Base class for Alexa-controlled HomeKit accessories."""
    
    def __init__(self, driver, display_name: str, alexa_device: 'AlexaDevice', 
                 device_manager: 'AlexaDeviceManager', aid: Optional[int] = None):
        """
        Initialize the base Alexa accessory.
        
        Args:
            driver: HAP driver instance
            display_name: Display name for HomeKit
            alexa_device: AlexaDevice instance
            device_manager: AlexaDeviceManager instance
            aid: Accessory ID (optional)
        """
        super().__init__(driver, display_name, aid=aid)
        
        self.alexa_device = alexa_device
        self.device_manager = device_manager
        self.current_state = False  # Track current on/off state
        
        logger.info(f"Initialized Alexa accessory: {display_name} ({alexa_device.type})")
    
    def _execute_alexa_command(self, command: str) -> bool:
        """
        Execute an Alexa voice command.
        
        Args:
            command: Command to execute ('on', 'off', etc.)
            
        Returns:
            True if command was executed successfully, False otherwise
        """
        try:
            success = self.device_manager.execute_alexa_command(
                self.alexa_device.name, command
            )
            
            if success:
                logger.info(f"HomeKit setting '{self.alexa_device.name}' to '{command}'")
            else:
                logger.error(f"Failed to execute command '{command}' for '{self.alexa_device.name}'")
            
            return success
            
        except Exception as e:
            logger.error(f"Error executing Alexa command '{command}': {e}")
            return False
    
    def stop(self):
        """Stop the accessory and cleanup."""
        super().stop()
        logger.debug(f"Stopped Alexa accessory: {self.display_name}")

class AlexaLightbulb(AlexaAccessoryBase):
    """HomeKit Lightbulb accessory for Alexa-controlled lights."""
    
    category = CATEGORY_LIGHTBULB
    
    def __init__(self, driver, display_name: str, alexa_device: 'AlexaDevice', 
                 device_manager: 'AlexaDeviceManager', aid: Optional[int] = None):
        """
        Initialize the Alexa lightbulb accessory.
        
        Args:
            driver: HAP driver instance
            display_name: Display name for HomeKit
            alexa_device: AlexaDevice instance
            device_manager: AlexaDeviceManager instance
            aid: Accessory ID (optional)
        """
        super().__init__(driver, display_name, alexa_device, device_manager, aid)
        
        # Add Lightbulb service
        self.lightbulb_service = self.add_preload_service('Lightbulb')
        
        # Add On characteristic with getter/setter
        self.on_char = self.lightbulb_service.configure_char('On')
        self.on_char.setter_callback = self._set_on_callback
        self.on_char.getter_callback = self._get_on_callback
        
        # Set initial state to off
        self.on_char.set_value(False)
        self.current_state = False
        
        logger.info(f"Created Alexa lightbulb accessory: {display_name}")
    
    def _set_on_callback(self, value: bool) -> None:
        """
        Callback when HomeKit requests to change the On state.
        
        Args:
            value: New on/off state
        """
        try:
            # Determine the command to execute
            command = 'on' if value else 'off'
            
            # Check if the device supports this command
            if not self.alexa_device.has_command(command):
                logger.error(f"Device '{self.alexa_device.name}' does not support command '{command}'")
                raise CharacteristicError(f"Command '{command}' not supported")
            
            # Execute the Alexa command
            success = self._execute_alexa_command(command)
            
            if success:
                # Update local state immediately (optimistic update)
                self.current_state = value
                logger.info(f"Successfully set light '{self.alexa_device.name}' to {value}")
            else:
                # If command failed, don't update state and raise error
                raise CharacteristicError(f"Failed to execute command '{command}'")
                
        except Exception as e:
            logger.error(f"Error in lightbulb setter callback: {e}")
            raise CharacteristicError(str(e))
    
    def _get_on_callback(self) -> bool:
        """
        Callback when HomeKit requests the current On state.
        
        Returns:
            Current on/off state
        """
        # Return the locally tracked state
        # Note: We don't poll Alexa for actual state as requested in requirements
        return self.current_state

class AlexaSwitch(AlexaAccessoryBase):
    """HomeKit Switch accessory for Alexa-controlled devices."""
    
    category = CATEGORY_SWITCH
    
    def __init__(self, driver, display_name: str, alexa_device: 'AlexaDevice', 
                 device_manager: 'AlexaDeviceManager', aid: Optional[int] = None):
        """
        Initialize the Alexa switch accessory.
        
        Args:
            driver: HAP driver instance
            display_name: Display name for HomeKit
            alexa_device: AlexaDevice instance
            device_manager: AlexaDeviceManager instance
            aid: Accessory ID (optional)
        """
        super().__init__(driver, display_name, alexa_device, device_manager, aid)
        
        # Add Switch service
        self.switch_service = self.add_preload_service('Switch')
        
        # Add On characteristic with getter/setter
        self.on_char = self.switch_service.configure_char('On')
        self.on_char.setter_callback = self._set_on_callback
        self.on_char.getter_callback = self._get_on_callback
        
        # Set initial state to off
        self.on_char.set_value(False)
        self.current_state = False
        
        logger.info(f"Created Alexa switch accessory: {display_name}")
    
    def _set_on_callback(self, value: bool) -> None:
        """
        Callback when HomeKit requests to change the On state.
        
        Args:
            value: New on/off state
        """
        try:
            # Determine the command to execute
            command = 'on' if value else 'off'
            
            # Check if the device supports this command
            if not self.alexa_device.has_command(command):
                logger.error(f"Device '{self.alexa_device.name}' does not support command '{command}'")
                raise CharacteristicError(f"Command '{command}' not supported")
            
            # Execute the Alexa command
            success = self._execute_alexa_command(command)
            
            if success:
                # Update local state immediately (optimistic update)
                self.current_state = value
                logger.info(f"Successfully set switch '{self.alexa_device.name}' to {value}")
            else:
                # If command failed, don't update state and raise error
                raise CharacteristicError(f"Failed to execute command '{command}'")
                
        except Exception as e:
            logger.error(f"Error in switch setter callback: {e}")
            raise CharacteristicError(str(e))
    
    def _get_on_callback(self) -> bool:
        """
        Callback when HomeKit requests the current On state.
        
        Returns:
            Current on/off state
        """
        # Return the locally tracked state
        # Note: We don't poll Alexa for actual state as requested in requirements
        return self.current_state

class AlexaTelevision(AlexaAccessoryBase):
    """HomeKit Television accessory for Alexa-controlled TVs."""
    
    category = CATEGORY_TELEVISION
    
    def __init__(self, driver, display_name: str, alexa_device: 'AlexaDevice', 
                 device_manager: 'AlexaDeviceManager', aid: Optional[int] = None):
        """
        Initialize the Alexa television accessory.
        
        Args:
            driver: HAP driver instance
            display_name: Display name for HomeKit
            alexa_device: AlexaDevice instance
            device_manager: AlexaDeviceManager instance
            aid: Accessory ID (optional)
        """
        super().__init__(driver, display_name, alexa_device, device_manager, aid)
        
        # Add Television service
        self.tv_service = self.add_preload_service('Television')
        
        # Configure TV service characteristics
        self.tv_service.configure_char('ConfiguredName', value=display_name)
        
        # Add Active characteristic (TV on/off)
        self.active_char = self.tv_service.configure_char('Active')
        self.active_char.setter_callback = self._set_active_callback
        self.active_char.getter_callback = self._get_active_callback
        
        # Set initial state to inactive
        self.active_char.set_value(0)  # 0 = inactive, 1 = active
        self.current_state = False
        
        logger.info(f"Created Alexa television accessory: {display_name}")
    
    def _set_active_callback(self, value: int) -> None:
        """
        Callback when HomeKit requests to change the Active state.
        
        Args:
            value: New active state (0 = inactive, 1 = active)
        """
        try:
            # Convert to boolean
            is_active = bool(value)
            
            # Determine the command to execute
            command = 'on' if is_active else 'off'
            
            # Check if the device supports this command
            if not self.alexa_device.has_command(command):
                logger.error(f"Device '{self.alexa_device.name}' does not support command '{command}'")
                raise CharacteristicError(f"Command '{command}' not supported")
            
            # Execute the Alexa command
            success = self._execute_alexa_command(command)
            
            if success:
                # Update local state immediately (optimistic update)
                self.current_state = is_active
                logger.info(f"Successfully set TV '{self.alexa_device.name}' to {is_active}")
            else:
                # If command failed, don't update state and raise error
                raise CharacteristicError(f"Failed to execute command '{command}'")
                
        except Exception as e:
            logger.error(f"Error in TV setter callback: {e}")
            raise CharacteristicError(str(e))
    
    def _get_active_callback(self) -> int:
        """
        Callback when HomeKit requests the current Active state.
        
        Returns:
            Current active state (0 = inactive, 1 = active)
        """
        # Return the locally tracked state
        # Note: We don't poll Alexa for actual state as requested in requirements
        return 1 if self.current_state else 0

def create_alexa_accessory(driver, alexa_device: 'AlexaDevice', 
                          device_manager: 'AlexaDeviceManager', 
                          aid: Optional[int] = None) -> AlexaAccessoryBase:
    """
    Factory function to create the appropriate Alexa accessory based on device type.
    
    Args:
        driver: HAP driver instance
        alexa_device: AlexaDevice instance
        device_manager: AlexaDeviceManager instance
        aid: Accessory ID (optional)
        
    Returns:
        Appropriate AlexaAccessoryBase subclass instance
    """
    device_type = alexa_device.type.lower()
    display_name = alexa_device.name
    
    if device_type in ['light', 'lamp', 'bulb']:
        return AlexaLightbulb(driver, display_name, alexa_device, device_manager, aid)
    elif device_type in ['tv', 'television']:
        return AlexaTelevision(driver, display_name, alexa_device, device_manager, aid)
    else:
        # Default to switch for unknown types
        logger.info(f"Using switch accessory for device type '{device_type}'")
        return AlexaSwitch(driver, display_name, alexa_device, device_manager, aid)

==================================================
File: /MiLumoHomeKitContextFull.py

File: /hue_light_accessory.py

"""
HomeKit Lightbulb accessory for Philips Hue lights.
Provides HomeKit integration using hap-python.
"""

import logging
import asyncio
from typing import Optional

from pyhap.accessory import Accessory
from pyhap.const import CATEGORY_LIGHTBULB

from hue_client import HueClient

logger = logging.getLogger(__name__)


class HueLightbulb(Accessory):
    """
    Custom HomeKit Lightbulb accessory for a Philips Hue light.
    Provides On/Off functionality and state synchronization.
    """
    
    category = CATEGORY_LIGHTBULB
    
    def __init__(self, driver, display_name: str, hue_light_id: str, hue_client: HueClient, 
                 poll_interval: int = 10):
        """
        Initialize HueLightbulb accessory.
        
        Args:
            driver: HAP-python AccessoryDriver
            display_name: Name to display in HomeKit
            hue_light_id: Hue Bridge light ID
            hue_client: HueClient instance for communication
            poll_interval: Polling interval in seconds (default: 10)
        """
        super().__init__(driver, display_name)
        
        self.hue_light_id = hue_light_id
        self.hue_client = hue_client
        self.poll_interval = poll_interval
        self._stop_polling = False
        self._polling_task = None
        
        logger.info(f"Initializing HomeKit accessory for Hue light '{display_name}' (ID: {hue_light_id})")
        
        # Add the Lightbulb service
        serv_light = self.add_preload_service('Lightbulb')
        
        # Configure the 'On' characteristic with setter only (no getter to avoid async issues)
        self.char_on = serv_light.configure_char(
            'On',
            value=False,  # Initial state, will be updated by polling
            setter_callback=self._set_on
        )
        
        # Start polling task when driver starts
        self._schedule_polling()
    
    def _schedule_polling(self) -> None:
        """Schedule the polling task to start when the event loop is available."""
        def start_polling():
            if hasattr(self.driver, 'loop') and self.driver.loop:
                self._polling_task = self.driver.loop.create_task(self._poll_hue_state())
            else:
                # If loop not available yet, schedule for later
                self.driver.loop.call_later(1, start_polling)
        
        if hasattr(self.driver, 'loop') and self.driver.loop:
            start_polling()
        else:
            # Schedule to start when driver starts
            original_start = self.driver.start
            def patched_start(*args, **kwargs):
                result = original_start(*args, **kwargs)
                start_polling()
                return result
            self.driver.start = patched_start
    
    def _set_on(self, value: bool) -> None:
        """
        Callback when HomeKit requests to change the 'On' characteristic.
        
        Args:
            value: True to turn on, False to turn off
        """
        logger.info(f"HomeKit setting light '{self.display_name}' (ID: {self.hue_light_id}) to {value}")
        
        try:
            # Send command to Hue Bridge synchronously
            success = self.hue_client.set_light_state(self.hue_light_id, value)
            
            if success:
                logger.info(f"Successfully set Hue light {self.hue_light_id} to {value}")
                # Update characteristic immediately for responsive feedback
                self.char_on.set_value(value, should_notify=False)
            else:
                logger.error(f"Failed to set Hue light {self.hue_light_id} to {value}")
                # Revert to previous state if command failed
                current_state = self.hue_client.get_light_state(self.hue_light_id)
                if current_state is not None:
                    self.char_on.set_value(current_state, should_notify=False)
                
        except Exception as e:
            logger.error(f"Error setting Hue light {self.hue_light_id} to {value}: {e}")
            # Try to revert to actual state
            try:
                current_state = self.hue_client.get_light_state(self.hue_light_id)
                if current_state is not None:
                    self.char_on.set_value(current_state, should_notify=False)
            except:
                pass
    
    
    async def _update_from_hue_state(self) -> None:
        """Update HomeKit characteristic from current Hue state."""
        try:
            current_hue_state = await asyncio.to_thread(self.hue_client.get_light_state, self.hue_light_id)
            
            if current_hue_state is not None:
                # Only update if state has changed to avoid unnecessary notifications
                if self.char_on.value != current_hue_state:
                    self.char_on.set_value(current_hue_state)
                    logger.debug(f"Updated HomeKit state for '{self.display_name}' to {current_hue_state}")
            else:
                logger.warning(f"Could not get current state for Hue light {self.hue_light_id}")
                
        except Exception as e:
            logger.error(f"Error updating state from Hue for {self.display_name}: {e}")
    
    async def _poll_hue_state(self) -> None:
        """
        Periodically poll Hue Bridge for light state and update HomeKit.
        This ensures HomeKit stays synchronized with physical state changes.
        """
        logger.info(f"Starting state polling for '{self.display_name}' every {self.poll_interval} seconds")
        
        # Initial state update
        await self._update_from_hue_state()
        
        while not self._stop_polling:
            try:
                await asyncio.sleep(self.poll_interval)
                
                if not self._stop_polling:
                    await self._update_from_hue_state()
                    
            except asyncio.CancelledError:
                logger.info(f"Polling cancelled for '{self.display_name}'")
                break
            except Exception as e:
                logger.error(f"Error in polling loop for '{self.display_name}': {e}")
                # Continue polling even if individual poll fails
                await asyncio.sleep(5)  # Short delay before retrying
        
        logger.info(f"Stopped polling for '{self.display_name}'")
    
    def stop_polling(self) -> None:
        """Stop the polling task."""
        self._stop_polling = True
        if self._polling_task and not self._polling_task.done():
            self._polling_task.cancel()
            logger.info(f"Cancelled polling task for '{self.display_name}'")
            
            # Wait for the task to actually cancel to avoid warnings
            try:
                import asyncio
                loop = asyncio.get_event_loop()
                if loop.is_running():
                    # Schedule a callback to wait for cancellation
                    def _wait_for_cancel():
                        try:
                            # This will suppress the warning about unawaited coroutine
                            self._polling_task = None
                        except:
                            pass
                    loop.call_soon(_wait_for_cancel)
            except:
                pass
    
    def __del__(self):
        """Cleanup when accessory is destroyed."""
        self.stop_polling()


class HueLightbulbBridge:
    """
    Helper class to manage multiple HueLightbulb accessories.
    Provides convenient methods for creating and managing Hue light accessories.
    """
    
    def __init__(self, hue_client: HueClient, poll_interval: int = 10):
        """
        Initialize the bridge helper.
        
        Args:
            hue_client: HueClient instance
            poll_interval: Default polling interval for accessories
        """
        self.hue_client = hue_client
        self.poll_interval = poll_interval
        self.accessories = []
    
    def create_accessory(self, driver, light_info: dict) -> HueLightbulb:
        """
        Create a HueLightbulb accessory for a Hue light.
        
        Args:
            driver: HAP-python AccessoryDriver
            light_info: Dictionary with light information (id, name, state)
            
        Returns:
            HueLightbulb accessory instance
        """
        accessory = HueLightbulb(
            driver=driver,
            display_name=light_info['name'],
            hue_light_id=light_info['id'],
            hue_client=self.hue_client,
            poll_interval=self.poll_interval
        )
        
        self.accessories.append(accessory)
        logger.info(f"Created accessory for light '{light_info['name']}' (ID: {light_info['id']})")
        
        return accessory
    
    def stop_all_polling(self) -> None:
        """Stop polling for all managed accessories."""
        logger.info("Stopping polling for all accessories")
        for accessory in self.accessories:
            accessory.stop_polling()
    
    def get_accessory_count(self) -> int:
        """Get the number of managed accessories."""
        return len(self.accessories)

==================================================
File: /hue_bridge_accessory.py

"""
HomeKit Bridge accessory for Philips Hue lights.
Creates a proper bridge that contains multiple light accessories.
"""

import logging
from typing import List

from pyhap.accessory import Bridge
from pyhap.const import CATEGORY_BRIDGE

from hue_client import HueClient
from hue_light_accessory import HueLightbulb

logger = logging.getLogger(__name__)


class HueBridge(Bridge):
    """
    HomeKit Bridge accessory that contains multiple Hue light accessories.
    """
    
    category = CATEGORY_BRIDGE
    
    def __init__(self, driver, hue_client: HueClient, lights: List[dict], poll_interval: int = 10):
        """
        Initialize the Hue Bridge.
        
        Args:
            driver: HAP-python AccessoryDriver
            hue_client: HueClient instance
            lights: List of light information dictionaries
            poll_interval: Polling interval for light states
        """
        super().__init__(driver, "Hue HomeKit Bridge")
        
        self.hue_client = hue_client
        self.poll_interval = poll_interval
        self.light_accessories = []
        
        logger.info(f"Creating Hue Bridge with {len(lights)} lights")
        
        # Create individual light accessories and add them to the bridge
        for light in lights:
            # Skip unreachable lights
            if not light.get("reachable", True):
                logger.warning(f"Skipping unreachable light: {light['name']}")
                continue
            
            try:
                # Create light accessory
                light_accessory = HueLightbulb(
                    driver=driver,
                    display_name=light['name'],
                    hue_light_id=light['id'],
                    hue_client=hue_client,
                    poll_interval=poll_interval
                )
                
                # Add to bridge
                self.add_accessory(light_accessory)
                self.light_accessories.append(light_accessory)
                
                logger.info(f"Added light '{light['name']}' (ID: {light['id']}) to bridge")
                
            except Exception as e:
                logger.error(f"Failed to create accessory for light '{light['name']}': {e}")
                continue
        
        logger.info(f"Hue Bridge created with {len(self.light_accessories)} light accessories")
    
    def stop_all_polling(self):
        """Stop polling for all light accessories."""
        logger.info("Stopping polling for all bridge accessories")
        for accessory in self.light_accessories:
            try:
                accessory.stop_polling()
            except Exception as e:
                logger.warning(f"Error stopping polling for {accessory.display_name}: {e}")
    
    def get_light_count(self) -> int:
        """Get the number of light accessories in the bridge."""
        return len(self.light_accessories)

==================================================
File: /hue_client.py

"""
Philips Hue Bridge client for HomeKit integration.
Handles discovery, authentication, and light control.
"""

import requests
import json
import time
import logging
from typing import Dict, List, Optional, Any

logger = logging.getLogger(__name__)


class HueClientError(Exception):
    """Base exception for HueClient errors."""
    pass


class HueDiscoveryError(HueClientError):
    """Exception raised when Hue Bridge discovery fails."""
    pass


class HueAuthenticationError(HueClientError):
    """Exception raised when Hue Bridge authentication fails."""
    pass


class HueAPIError(HueClientError):
    """Exception raised when Hue API calls fail."""
    pass


class HueClient:
    """Client for communicating with Philips Hue Bridge."""
    
    def __init__(self, bridge_ip: Optional[str] = None, username: Optional[str] = None, 
                 config_file: str = "config/hue_config.json"):
        """
        Initialize HueClient.
        
        Args:
            bridge_ip: IP address of Hue Bridge (will discover if None)
            username: API username (will authenticate if None)
            config_file: Path to configuration file
        """
        self.bridge_ip = bridge_ip
        self.username = username
        self.config_file = config_file
        self.base_url = None
        
        # Load existing configuration
        self._load_config()
        
        # Discover bridge if needed
        if not self.bridge_ip:
            logger.info("Discovering Hue Bridge...")
            self.discover_bridge()
            self._save_config()
        
        # Authenticate if needed
        if not self.username:
            logger.info("Authenticating with Hue Bridge...")
            self.authenticate()
            self._save_config()
        
        self.base_url = f"http://{self.bridge_ip}/api/{self.username}"
        logger.info(f"Connected to Hue Bridge at {self.bridge_ip} with user {self.username}")
    
    def _load_config(self) -> None:
        """Load configuration from file."""
        try:
            with open(self.config_file, "r") as f:
                config = json.load(f)
                self.bridge_ip = config.get("bridge_ip")
                self.username = config.get("username")
                logger.debug(f"Loaded config from {self.config_file}")
        except (FileNotFoundError, json.JSONDecodeError) as e:
            logger.debug(f"Could not load config from {self.config_file}: {e}")
    
    def _save_config(self) -> None:
        """Save configuration to file."""
        try:
            import os
            os.makedirs(os.path.dirname(self.config_file), exist_ok=True)
            
            config = {
                "bridge_ip": self.bridge_ip,
                "username": self.username
            }
            with open(self.config_file, "w") as f:
                json.dump(config, f, indent=2)
            logger.debug(f"Saved config to {self.config_file}")
        except Exception as e:
            logger.error(f"Failed to save config to {self.config_file}: {e}")
    
    def discover_bridge(self) -> None:
        """
        Discover Hue Bridge IP address.
        
        Raises:
            HueDiscoveryError: If discovery fails
        """
        try:
            logger.debug("Attempting to discover Hue Bridge via discovery service")
            response = requests.get("https://discovery.meethue.com/", timeout=10)
            response.raise_for_status()
            bridges = response.json()
            
            if not bridges:
                raise HueDiscoveryError("No Hue Bridge found via discovery service")
            
            self.bridge_ip = bridges[0]["internalipaddress"]
            logger.info(f"Discovered bridge IP: {self.bridge_ip}")
            
        except requests.exceptions.RequestException as e:
            raise HueDiscoveryError(f"Failed to discover Hue Bridge: {e}")
        except (KeyError, IndexError) as e:
            raise HueDiscoveryError(f"Invalid discovery response format: {e}")
    
    def authenticate(self, max_attempts: int = 3) -> None:
        """
        Authenticate with Hue Bridge to get username.
        
        Args:
            max_attempts: Maximum number of authentication attempts
            
        Raises:
            HueAuthenticationError: If authentication fails
        """
        if not self.bridge_ip:
            raise HueAuthenticationError("Bridge IP not available for authentication")
        
        for attempt in range(max_attempts):
            try:
                print(f"\nPress the physical link button on your Hue Bridge now...")
                print(f"Attempt {attempt + 1} of {max_attempts}")
                input("Press Enter after pressing the button...")
                
                logger.debug(f"Authentication attempt {attempt + 1}")
                response = requests.post(
                    f"http://{self.bridge_ip}/api",
                    json={"devicetype": "hap_python_hue#homekit_bridge"},
                    timeout=10
                )
                response.raise_for_status()
                result = response.json()
                
                if not result:
                    raise HueAuthenticationError("Empty response from bridge")
                
                if "success" in result[0]:
                    self.username = result[0]["success"]["username"]
                    logger.info(f"Authentication successful. Username: {self.username}")
                    return
                elif "error" in result[0]:
                    error_type = result[0]["error"]["type"]
                    if error_type == 101:  # Link button not pressed
                        logger.warning("Link button not pressed, retrying...")
                        continue
                    else:
                        raise HueAuthenticationError(f"Authentication error: {result[0]['error']}")
                else:
                    raise HueAuthenticationError(f"Unexpected response: {result}")
                    
            except requests.exceptions.RequestException as e:
                logger.error(f"Network error during authentication: {e}")
                if attempt == max_attempts - 1:
                    raise HueAuthenticationError(f"Failed to authenticate after {max_attempts} attempts: {e}")
        
        raise HueAuthenticationError(f"Failed to authenticate after {max_attempts} attempts")
    
    def get_lights(self) -> List[Dict[str, Any]]:
        """
        Fetch list of all lights from Hue Bridge.
        
        Returns:
            List of light dictionaries with id, name, and state
            
        Raises:
            HueAPIError: If API call fails
        """
        try:
            logger.debug("Fetching lights from Hue Bridge")
            response = requests.get(f"{self.base_url}/lights", timeout=10)
            response.raise_for_status()
            lights_data = response.json()
            
            # Check for API errors in response
            if isinstance(lights_data, list) and lights_data and "error" in lights_data[0]:
                raise HueAPIError(f"Hue API error: {lights_data[0]['error']}")
            
            lights = []
            for light_id, data in lights_data.items():
                try:
                    light_info = {
                        "id": light_id,
                        "name": data["name"],
                        "state": data["state"]["on"],
                        "reachable": data["state"].get("reachable", True)
                    }
                    lights.append(light_info)
                    logger.debug(f"Found light: {light_info['name']} (ID: {light_id})")
                except KeyError as e:
                    logger.warning(f"Skipping light {light_id} due to missing data: {e}")
                    continue
            
            logger.info(f"Found {len(lights)} lights")
            return lights
            
        except requests.exceptions.RequestException as e:
            raise HueAPIError(f"Failed to fetch lights: {e}")
    
    def set_light_state(self, light_id: str, on_state: bool) -> bool:
        """
        Set the on/off state of a specific Hue light.
        
        Args:
            light_id: ID of the light
            on_state: True to turn on, False to turn off
            
        Returns:
            True if successful, False otherwise
        """
        try:
            logger.debug(f"Setting light {light_id} to {on_state}")
            response = requests.put(
                f"{self.base_url}/lights/{light_id}/state",
                json={"on": on_state},
                timeout=5
            )
            response.raise_for_status()
            
            result = response.json()
            if isinstance(result, list) and result and "error" in result[0]:
                logger.error(f"Error setting light {light_id} state: {result[0]['error']}")
                return False
            
            logger.debug(f"Successfully set light {light_id} to {on_state}")
            return True
            
        except requests.exceptions.RequestException as e:
            logger.error(f"Failed to set light {light_id} state to {on_state}: {e}")
            return False
    
    def get_light_state(self, light_id: str) -> Optional[bool]:
        """
        Get the current on/off state of a specific Hue light.
        
        Args:
            light_id: ID of the light
            
        Returns:
            True if on, False if off, None if error
        """
        try:
            logger.debug(f"Getting state for light {light_id}")
            response = requests.get(f"{self.base_url}/lights/{light_id}", timeout=5)
            response.raise_for_status()
            data = response.json()
            
            if isinstance(data, list) and data and "error" in data[0]:
                logger.error(f"Error getting light {light_id} state: {data[0]['error']}")
                return None
            
            state = data["state"]["on"]
            logger.debug(f"Light {light_id} state: {state}")
            return state
            
        except (requests.exceptions.RequestException, KeyError) as e:
            logger.error(f"Failed to get light {light_id} state: {e}")
            return None
    
    def test_connection(self) -> bool:
        """
        Test connection to Hue Bridge.
        
        Returns:
            True if connection is working, False otherwise
        """
        try:
            logger.debug("Testing connection to Hue Bridge")
            response = requests.get(f"{self.base_url}/config", timeout=5)
            response.raise_for_status()
            data = response.json()
            
            if isinstance(data, list) and data and "error" in data[0]:
                logger.error(f"Connection test failed: {data[0]['error']}")
                return False
            
            logger.info("Connection to Hue Bridge successful")
            return True
            
        except requests.exceptions.RequestException as e:
            logger.error(f"Connection test failed: {e}")
            return False

==================================================
File: /main.py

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
  %(prog)s                                    # Auto-discover Hue Bridge
  %(prog)s --bridge-ip 192.168.1.100         # Use specific Hue Bridge IP
  %(prog)s --port 51827 --poll-interval 15   # Custom HomeKit port and polling
  %(prog)s --debug                           # Enable debug logging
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


==================================================


==================================================
File: /test_command_execution.py

#!/usr/bin/env python3
"""
Quick test script to verify Alexa command execution works.
"""

import logging
import sys
import os

# Add current directory to path for imports
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from config_manager import ConfigManager
from alexa_device_manager import AlexaDeviceManager

# Configure logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

def test_command_execution():
    """Test Alexa device command execution."""
    
    print("🧪 Testing Alexa Command Execution")
    print("=" * 50)
    
    try:
        # Initialize components
        print("1. Initializing configuration manager...")
        config_manager = ConfigManager("config")
        
        print("2. Initializing Alexa device manager...")
        device_manager = AlexaDeviceManager(
            config_manager=config_manager,
            force_mock_player=True  # Force mock for testing
        )
        
        print("3. Listing available devices:")
        devices = device_manager.get_devices()
        for device in devices:
            print(f"   - {device.name} ({device.type})")
            print(f"     Commands: {list(device.commands.keys())}")
        
        if not devices:
            print("   No devices found!")
            return False
        
        print("\n4. Testing command execution:")
        
        # Test Angel light commands
        if device_manager.get_device("Angel"):
            print("   Testing Angel light commands...")
            
            # Test turning on
            result = device_manager.execute_alexa_command("Angel", "on")
            print(f"   Angel ON: {'✅ Success' if result else '❌ Failed'}")
            
            # Test turning off
            result = device_manager.execute_alexa_command("Angel", "off")
            print(f"   Angel OFF: {'✅ Success' if result else '❌ Failed'}")
        
        # Test Samsung TV commands
        if device_manager.get_device("Samsung"):
            print("   Testing Samsung TV commands...")
            
            # Test turning on
            result = device_manager.execute_alexa_command("Samsung", "on")
            print(f"   Samsung ON: {'✅ Success' if result else '❌ Failed'}")
            
            # Test turning off
            result = device_manager.execute_alexa_command("Samsung", "off")
            print(f"   Samsung OFF: {'✅ Success' if result else '❌ Failed'}")
        
        # Test invalid commands
        print("   Testing error handling...")
        result = device_manager.execute_alexa_command("Angel", "invalid_command")
        print(f"   Invalid command: {'❌ Correctly failed' if not result else '⚠️ Should have failed'}")
        
        result = device_manager.execute_alexa_command("NonExistentDevice", "on")
        print(f"   Non-existent device: {'❌ Correctly failed' if not result else '⚠️ Should have failed'}")
        
        print("\n5. Testing device manager status:")
        status = device_manager.get_status()
        print(f"   Device count: {status['device_count']}")
        print(f"   MP3 files count: {status['mp3_files_count']}")
        print(f"   MP3 player status: {status['mp3_player']['is_playing']}")
        
        print("\n✅ All tests completed successfully!")
        return True
        
    except Exception as e:
        print(f"\n❌ Test failed: {e}")
        return False
    
    finally:
        # Cleanup
        if 'device_manager' in locals():
            device_manager.shutdown()

if __name__ == "__main__":
    success = test_command_execution()
    sys.exit(0 if success else 1)

==================================================
File: /alexa_device_manager.py

"""
Alexa Device Manager for MiLumoHomeKit
Manages Alexa-controlled devices and their voice commands.
"""

import os
import logging
from typing import Dict, List, Any, Optional, Union, Set, Tuple
from pathlib import Path
from dataclasses import dataclass, asdict, field
import threading
import time

from config_manager import ConfigManager
from mp3_player import MP3Player, create_mp3_player

logger = logging.getLogger(__name__)

@dataclass
class GroupMember:
    """Represents a member of a group device."""
    kind: str
    id: str

    @classmethod
    def from_raw(cls, raw: Union[str, Dict[str, Any], 'GroupMember']) -> Optional['GroupMember']:
        if isinstance(raw, GroupMember):
            return raw
        if isinstance(raw, str):
            normalized = raw.strip()
            if not normalized:
                return None
            return cls(kind='rest', id=normalized)
        if isinstance(raw, dict):
            kind = str(raw.get('kind', 'rest')).strip().lower() or 'rest'
            identifier = raw.get('id') or raw.get('name')
            if not identifier:
                logger.warning(f"Group member entry missing identifier: {raw}")
                return None
            identifier = str(identifier).strip()
            if not identifier:
                logger.warning(f"Group member entry has empty identifier: {raw}")
                return None
            return cls(kind=kind, id=identifier)
        logger.warning(f"Unsupported group member entry type: {raw!r}")
        return None

    @classmethod
    def parse_list(cls, raw_members: Optional[List[Any]]) -> List['GroupMember']:
        if not raw_members:
            return []
        normalized: List[GroupMember] = []
        for entry in raw_members:
            member = cls.from_raw(entry)
            if member:
                normalized.append(member)
        return normalized


@dataclass
class AlexaDevice:
    """Represents an Alexa-controlled device."""
    name: str
    type: str
    commands: Dict[str, Union[str, Dict[str, Any]]] = field(default_factory=dict)
    members: List[GroupMember] = field(default_factory=list)
    
    def __post_init__(self):
        """Validate device data after initialization."""
        if not self.name:
            raise ValueError("Device name cannot be empty")
        
        if not self.type:
            raise ValueError("Device type cannot be empty")
        
        self.type = self.type.strip().lower()
        
        if self.commands is None:
            self.commands = {}
        if not isinstance(self.commands, dict):
            raise ValueError("Commands must be a dictionary")
        
        if self.members is None:
            self.members = []
        if not isinstance(self.members, list):
            raise ValueError("Members must be a list")
        
        cleaned_members: List[GroupMember] = []
        for member in self.members:
            parsed = GroupMember.from_raw(member)
            if parsed and parsed.id != self.name:
                cleaned_members.append(parsed)
            elif parsed and parsed.id == self.name:
                logger.warning(f"Group '{self.name}' references itself; skipping member.")
        self.members = cleaned_members
        
        if not self.is_group() and not self.commands:
            raise ValueError("Device must have at least one command")
        
        valid_types = ['light', 'switch', 'tv', 'fan', 'outlet', 'group']
        if self.type not in valid_types:
            logger.warning(f"Device type '{self.type}' not in standard types: {valid_types}")
    
    def has_command(self, command: str) -> bool:
        """Check if the device has a specific command."""
        return command in self.commands
    
    def get_mp3_file(self, command: str) -> Optional[str]:
        """Get the MP3 file for a command."""
        cmd_value = self.commands.get(command)
        if isinstance(cmd_value, str):
            return cmd_value
        return None
    
    def get_command_url(self, command: str) -> Optional[str]:
        """Get the URL for a command."""
        cmd_value = self.commands.get(command)
        if isinstance(cmd_value, dict) and cmd_value.get('type') == 'url':
            return cmd_value.get('url')
        return None
    
    def is_url_command(self, command: str) -> bool:
        """Check if a command is a URL command."""
        cmd_value = self.commands.get(command)
        return isinstance(cmd_value, dict) and cmd_value.get('type') == 'url'
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary for JSON serialization."""
        return asdict(self)
    
    def is_group(self) -> bool:
        """Determine if this device represents a group."""
        return self.type == 'group'

class AlexaDeviceManager:
    """Manages Alexa devices and command execution."""
    
    def __init__(self, config_manager: ConfigManager, mp3_directory: str = None, 
                 force_mock_player: bool = False):
        """
        Initialize the Alexa device manager.
        
        Args:
            config_manager: Configuration manager instance
            mp3_directory: Directory containing MP3 files
            force_mock_player: Force use of mock MP3 player for testing
        """
        self.config_manager = config_manager
        self.devices: Dict[str, AlexaDevice] = {}
        self.mp3_player: Optional[MP3Player] = None
        self.force_mock_player = force_mock_player
        
        # Setup MP3 directory
        if mp3_directory:
            self.mp3_directory = Path(mp3_directory)
        else:
            self.mp3_directory = Path("media/mp3s")
        
        self.mp3_directory.mkdir(parents=True, exist_ok=True)
        
        # Thread safety
        self._lock = threading.RLock()
        
        logger.info(f"AlexaDeviceManager initialized - MP3 directory: {self.mp3_directory}")
        
        # Load initial configuration
        self._load_devices_config()
        self._initialize_mp3_player()
    
    def _load_devices_config(self) -> None:
        """Load devices configuration from file."""
        try:
            if self.config_manager.config_exists('devices'):
                config = self.config_manager.load_config('devices')
            else:
                logger.info("No devices configuration found, creating default")
                config = self.config_manager.create_default_devices_config()
                self.config_manager.save_config('devices', config)
            
            # Load devices from configuration
            self._load_devices_from_config(config)
            
            # Update MP3 directory if specified in config
            if 'mp3_directory' in config:
                config_mp3_dir = Path(config['mp3_directory'])
                if config_mp3_dir != self.mp3_directory:
                    logger.info(f"Updating MP3 directory from config: {config_mp3_dir}")
                    self.mp3_directory = config_mp3_dir
                    self.mp3_directory.mkdir(parents=True, exist_ok=True)
            
        except Exception as e:
            logger.error(f"Error loading devices configuration: {e}")
            # Continue with empty device list
            self.devices = {}
    
    def _load_devices_from_config(self, config: Dict[str, Any]) -> None:
        """Load devices from configuration dictionary."""
        with self._lock:
            self.devices.clear()
            
            alexa_devices = config.get('alexa_devices', [])
            for device_data in alexa_devices:
                try:
                    raw_members = device_data.get('members', [])
                    members = GroupMember.parse_list(raw_members)
                    device = AlexaDevice(
                        name=device_data['name'],
                        type=device_data['type'],
                        commands=device_data.get('commands', {}),
                        members=members
                    )
                    self.devices[device.name] = device
                    logger.debug(f"Loaded device: {device.name} ({device.type})")
                    
                except Exception as e:
                    logger.error(f"Error loading device {device_data}: {e}")
            
            logger.info(f"Loaded {len(self.devices)} Alexa devices")
    
    def _initialize_mp3_player(self) -> None:
        """Initialize the MP3 player with audio configuration."""
        try:
            # Get audio configuration
            if self.config_manager.config_exists('devices'):
                config = self.config_manager.load_config('devices')
                audio_config = config.get('audio_config', {})
            else:
                audio_config = {}
            
            # Create MP3 player
            self.mp3_player = create_mp3_player(
                audio_config=audio_config,
                force_mock=self.force_mock_player
            )
            
            logger.info("MP3 player initialized successfully")
            
        except Exception as e:
            logger.error(f"Error initializing MP3 player: {e}")
            # Create mock player as fallback
            self.mp3_player = create_mp3_player(force_mock=True)
    
    def get_devices(self) -> List[AlexaDevice]:
        """
        Get all Alexa devices.
        
        Returns:
            List of AlexaDevice objects
        """
        with self._lock:
            return list(self.devices.values())
    
    def get_device(self, name: str) -> Optional[AlexaDevice]:
        """
        Get a specific device by name.
        
        Args:
            name: Device name
            
        Returns:
            AlexaDevice object or None if not found
        """
        with self._lock:
            return self.devices.get(name)
    
    def add_device(
        self,
        name: str,
        device_type: str,
        commands: Optional[Dict[str, Union[str, Dict[str, Any]]]] = None,
        members: Optional[List[Any]] = None
    ) -> bool:
        """
        Add a new Alexa device.
        
        Args:
            name: Device name
            device_type: Device type (light, switch, tv, etc.)
            commands: Dictionary mapping command names to MP3 files or URL objects
            members: Optional list of member device names (for groups)
            
        Returns:
            True if added successfully, False otherwise
        """
        try:
            with self._lock:
                # Check if device already exists
                if name in self.devices:
                    logger.warning(f"Device '{name}' already exists")
                    return False
                
                # Create and validate device
                normalized_members = GroupMember.parse_list(members)
                device = AlexaDevice(
                    name=name,
                    type=device_type,
                    commands=commands or {},
                    members=normalized_members
                )
                
                # Validate MP3 files exist
                missing_files = []
                if commands:
                    for command, cmd_value in commands.items():
                        if isinstance(cmd_value, str):
                            mp3_path = self.mp3_directory / cmd_value
                            if not mp3_path.exists():
                                missing_files.append(cmd_value)
                
                if missing_files:
                    logger.warning(f"MP3 files not found for device '{name}': {missing_files}")
                    # Continue anyway - files might be uploaded later
                
                # Add device
                self.devices[name] = device
                
                # Save configuration
                self._save_devices_config()
                
                logger.info(f"Added Alexa device: {name} ({device_type})")
                return True
                
        except Exception as e:
            logger.error(f"Error adding device '{name}': {e}")
            return False
    
    def update_device(
        self,
        name: str,
        device_type: Optional[str] = None,
        commands: Optional[Dict[str, Union[str, Dict[str, Any]]]] = None,
        members: Optional[List[Any]] = None
    ) -> bool:
        """
        Update an existing Alexa device.
        
        Args:
            name: Device name
            device_type: New device type (optional)
            commands: New commands dictionary (optional)
            members: New members list (optional)
            
        Returns:
            True if updated successfully, False otherwise
        """
        try:
            with self._lock:
                # Check if device exists
                if name not in self.devices:
                    logger.error(f"Device '{name}' not found")
                    return False
                
                device = self.devices[name]
                
                # Update fields if provided
                if device_type is not None:
                    device.type = device_type
                
                if commands is not None:
                    device.commands = commands or {}
                
                if members is not None:
                    device.members = GroupMember.parse_list(members)
                
                # Re-validate device
                device.__post_init__()
                
                # Save configuration
                self._save_devices_config()
                
                logger.info(f"Updated Alexa device: {name}")
                return True
                
        except Exception as e:
            logger.error(f"Error updating device '{name}': {e}")
            return False
    
    def remove_device(self, name: str) -> bool:
        """
        Remove an Alexa device.
        
        Args:
            name: Device name
            
        Returns:
            True if removed successfully, False otherwise
        """
        try:
            with self._lock:
                if name not in self.devices:
                    logger.warning(f"Device '{name}' not found")
                    return False
                
                del self.devices[name]
                
                # Save configuration
                self._save_devices_config()
                
                logger.info(f"Removed Alexa device: {name}")
                return True
                
        except Exception as e:
            logger.error(f"Error removing device '{name}': {e}")
            return False
    
    def execute_alexa_command(self, device_name: str, command: str) -> bool:
        """
        Execute an Alexa voice command for a device.
        
        Args:
            device_name: Name of the device
            command: Command to execute (e.g., 'on', 'off')
            
        Returns:
            True if command was queued successfully, False otherwise
        """
        try:
            with self._lock:
                # Get device
                device = self.devices.get(device_name)
                if not device:
                    logger.error(f"Device '{device_name}' not found")
                    return False
                
                # Get MP3 file for command
                mp3_file = device.get_mp3_file(command)
                if not mp3_file:
                    logger.error(f"Command '{command}' not found for device '{device_name}'")
                    return False
                
                # Build full path to MP3 file
                mp3_path = self.mp3_directory / mp3_file
                if not mp3_path.exists():
                    logger.error(f"MP3 file not found: {mp3_path}")
                    return False
                
                # Queue MP3 for playback
                if self.mp3_player:
                    success = self.mp3_player.play_mp3(str(mp3_path))
                    if success:
                        logger.info(f"Queued command '{command}' for device '{device_name}' -> {mp3_file}")
                    else:
                        logger.error(f"Failed to queue MP3: {mp3_path}")
                    return success
                else:
                    logger.error("MP3 player not initialized")
                    return False
                    
        except Exception as e:
            logger.error(f"Error executing command '{command}' for device '{device_name}': {e}")
            return False
    
    def _save_devices_config(self) -> None:
        """Save current devices configuration to file."""
        try:
            # Build configuration dictionary
            config = {
                'version': '1.0',
                'mp3_directory': str(self.mp3_directory),
                'alexa_devices': [device.to_dict() for device in self.devices.values()]
            }
            
            # Add audio config if it exists
            if self.config_manager.config_exists('devices'):
                existing_config = self.config_manager.load_config('devices')
                if 'audio_config' in existing_config:
                    config['audio_config'] = existing_config['audio_config']
            
            # Save configuration
            self.config_manager.save_config('devices', config)
            logger.debug("Devices configuration saved")
            
        except Exception as e:
            logger.error(f"Error saving devices configuration: {e}")
    
    def list_mp3_files(self) -> List[str]:
        """
        List all MP3 files in the MP3 directory.
        
        Returns:
            List of MP3 filenames
        """
        try:
            mp3_files = []
            if self.mp3_directory.exists():
                for file_path in self.mp3_directory.glob('*.mp3'):
                    mp3_files.append(file_path.name)
            
            mp3_files.sort()
            return mp3_files
            
        except Exception as e:
            logger.error(f"Error listing MP3 files: {e}")
            return []
    
    def validate_device_mp3_files(self, device_name: str) -> Dict[str, bool]:
        """
        Validate that all MP3 files for a device exist.
        
        Args:
            device_name: Name of the device
            
        Returns:
            Dictionary mapping command names to file existence status
        """
        result = {}
        
        device = self.get_device(device_name)
        if not device:
            return result
        
        for command, mp3_file in device.commands.items():
            mp3_path = self.mp3_directory / mp3_file
            result[command] = mp3_path.exists()
        
        return result
    
    def get_status(self) -> Dict[str, Any]:
        """
        Get status information about the device manager.
        
        Returns:
            Dictionary containing status information
        """
        with self._lock:
            mp3_player_status = self.mp3_player.get_status() if self.mp3_player else {}
            
            return {
                'device_count': len(self.devices),
                'devices': [device.name for device in self.devices.values()],
                'mp3_directory': str(self.mp3_directory),
                'mp3_files_count': len(self.list_mp3_files()),
                'mp3_player': mp3_player_status
            }
    
    def shutdown(self) -> None:
        """Shutdown the device manager and cleanup resources."""
        logger.info("Shutting down Alexa device manager")
        
        if self.mp3_player:
            self.mp3_player.shutdown()
        
        with self._lock:
            self.devices.clear()
        
        logger.info("Alexa device manager shutdown complete")

==================================================
File: /hue_bridge_accessory.py

"""
HomeKit Bridge accessory for Philips Hue lights.
Creates a proper bridge that contains multiple light accessories.
"""

import logging
from typing import List

from pyhap.accessory import Bridge
from pyhap.const import CATEGORY_BRIDGE

from hue_client import HueClient
from hue_light_accessory import HueLightbulb

logger = logging.getLogger(__name__)


class HueBridge(Bridge):
    """
    HomeKit Bridge accessory that contains multiple Hue light accessories.
    """
    
    category = CATEGORY_BRIDGE
    
    def __init__(self, driver, hue_client: HueClient, lights: List[dict], poll_interval: int = 10):
        """
        Initialize the Hue Bridge.
        
        Args:
            driver: HAP-python AccessoryDriver
            hue_client: HueClient instance
            lights: List of light information dictionaries
            poll_interval: Polling interval for light states
        """
        super().__init__(driver, "Hue HomeKit Bridge")
        
        self.hue_client = hue_client
        self.poll_interval = poll_interval
        self.light_accessories = []
        
        logger.info(f"Creating Hue Bridge with {len(lights)} lights")
        
        # Create individual light accessories and add them to the bridge
        for light in lights:
            # Skip unreachable lights
            if not light.get("reachable", True):
                logger.warning(f"Skipping unreachable light: {light['name']}")
                continue
            
            try:
                # Create light accessory
                light_accessory = HueLightbulb(
                    driver=driver,
                    display_name=light['name'],
                    hue_light_id=light['id'],
                    hue_client=hue_client,
                    poll_interval=poll_interval
                )
                
                # Add to bridge
                self.add_accessory(light_accessory)
                self.light_accessories.append(light_accessory)
                
                logger.info(f"Added light '{light['name']}' (ID: {light['id']}) to bridge")
                
            except Exception as e:
                logger.error(f"Failed to create accessory for light '{light['name']}': {e}")
                continue
        
        logger.info(f"Hue Bridge created with {len(self.light_accessories)} light accessories")
    
    def stop_all_polling(self):
        """Stop polling for all light accessories."""
        logger.info("Stopping polling for all bridge accessories")
        for accessory in self.light_accessories:
            try:
                accessory.stop_polling()
            except Exception as e:
                logger.warning(f"Error stopping polling for {accessory.display_name}: {e}")
    
    def get_light_count(self) -> int:
        """Get the number of light accessories in the bridge."""
        return len(self.light_accessories)

==================================================
File: /test_rest_api.py

#!/usr/bin/env python3
"""
Test script for the REST API server.
"""

import logging
import sys
import os
import time
import requests
import json
from pathlib import Path

# Add current directory to path for imports
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from config_manager import ConfigManager
from alexa_device_manager import AlexaDeviceManager
from rest_api_server import RestAPIServer

# Configure logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

def test_rest_api():
    """Test the REST API server."""
    
    print("🌐 Testing REST API Server")
    print("=" * 50)
    
    device_manager = None
    api_server = None
    
    try:
        # Initialize components
        print("1. Initializing components...")
        config_manager = ConfigManager("config")
        
        device_manager = AlexaDeviceManager(
            config_manager=config_manager,
            force_mock_player=True
        )
        
        api_server = RestAPIServer(device_manager, port=8081)  # Use different port
        api_server.start()
        
        # Wait for server to start
        time.sleep(2)
        
        base_url = "http://127.0.0.1:8081"
        
        print("2. Testing health check...")
        response = requests.get(f"{base_url}/health")
        print(f"   Health check: {'✅ Pass' if response.status_code == 200 else '❌ Fail'}")
        if response.status_code == 200:
            data = response.json()
            print(f"   Service: {data.get('service')}")
            print(f"   Version: {data.get('version')}")
        
        print("3. Testing device listing...")
        response = requests.get(f"{base_url}/alexa-devices")
        print(f"   Device listing: {'✅ Pass' if response.status_code == 200 else '❌ Fail'}")
        if response.status_code == 200:
            data = response.json()
            print(f"   Found {data.get('count', 0)} devices")
            for device in data.get('devices', []):
                print(f"     - {device['name']} ({device['type']})")
        
        print("4. Testing command execution...")
        command_data = {"command": "on"}
        response = requests.post(f"{base_url}/alexa-devices/Angel/command", 
                               json=command_data)
        print(f"   Angel ON command: {'✅ Pass' if response.status_code == 200 else '❌ Fail'}")
        
        command_data = {"command": "off"}
        response = requests.post(f"{base_url}/alexa-devices/Samsung/command", 
                               json=command_data)
        print(f"   Samsung OFF command: {'✅ Pass' if response.status_code == 200 else '❌ Fail'}")
        
        print("5. Testing MP3 file listing...")
        response = requests.get(f"{base_url}/mp3-files")
        print(f"   MP3 file listing: {'✅ Pass' if response.status_code == 200 else '❌ Fail'}")
        if response.status_code == 200:
            data = response.json()
            print(f"   Found {data.get('count', 0)} MP3 files")
            for filename in data.get('files', []):
                print(f"     - {filename}")
        
        print("6. Testing system status...")
        response = requests.get(f"{base_url}/status")
        print(f"   System status: {'✅ Pass' if response.status_code == 200 else '❌ Fail'}")
        if response.status_code == 200:
            data = response.json()
            status = data.get('status', {})
            print(f"   Service: {status.get('service')}")
            print(f"   API running: {status.get('api_server', {}).get('running')}")
            alexa_status = status.get('alexa_devices', {})
            print(f"   Device count: {alexa_status.get('device_count')}")
        
        print("7. Testing audio test...")
        response = requests.post(f"{base_url}/test-audio")
        print(f"   Audio test: {'✅ Pass' if response.status_code == 200 else '❌ Fail'}")
        
        print("8. Testing device addition...")
        new_device = {
            "name": "Test Device",
            "type": "switch",
            "commands": {
                "on": "test_on.mp3",
                "off": "test_off.mp3"
            }
        }
        response = requests.post(f"{base_url}/alexa-devices", json=new_device)
        print(f"   Add device: {'✅ Pass' if response.status_code == 201 else '❌ Fail'}")
        
        if response.status_code == 201:
            # Test updating the device
            print("9. Testing device update...")
            update_data = {
                "type": "light",
                "commands": {
                    "on": "updated_on.mp3",
                    "off": "updated_off.mp3"
                }
            }
            response = requests.put(f"{base_url}/alexa-devices/Test Device", json=update_data)
            print(f"   Update device: {'✅ Pass' if response.status_code == 200 else '❌ Fail'}")
            
            # Test deleting the device
            print("10. Testing device deletion...")
            response = requests.delete(f"{base_url}/alexa-devices/Test Device")
            print(f"   Delete device: {'✅ Pass' if response.status_code == 200 else '❌ Fail'}")
        
        print("11. Testing error handling...")
        # Test invalid device command
        response = requests.post(f"{base_url}/alexa-devices/NonExistent/command", 
                               json={"command": "on"})
        print(f"   Invalid device: {'✅ Pass' if response.status_code == 400 else '❌ Fail'}")
        
        # Test invalid endpoint
        response = requests.get(f"{base_url}/invalid-endpoint")
        print(f"   Invalid endpoint: {'✅ Pass' if response.status_code == 404 else '❌ Fail'}")
        
        print("\n✅ REST API tests completed!")
        return True
        
    except Exception as e:
        print(f"\n❌ REST API test failed: {e}")
        return False
    
    finally:
        # Cleanup
        if api_server:
            api_server.stop()
        if device_manager:
            device_manager.shutdown()

if __name__ == "__main__":
    success = test_rest_api()
    sys.exit(0 if success else 1)

==================================================
File: /hue_client.py

"""
Philips Hue Bridge client for HomeKit integration.
Handles discovery, authentication, and light control.
"""

import requests
import json
import time
import logging
from typing import Dict, List, Optional, Any

logger = logging.getLogger(__name__)


class HueClientError(Exception):
    """Base exception for HueClient errors."""
    pass


class HueDiscoveryError(HueClientError):
    """Exception raised when Hue Bridge discovery fails."""
    pass


class HueAuthenticationError(HueClientError):
    """Exception raised when Hue Bridge authentication fails."""
    pass


class HueAPIError(HueClientError):
    """Exception raised when Hue API calls fail."""
    pass


class HueClient:
    """Client for communicating with Philips Hue Bridge."""
    
    def __init__(self, bridge_ip: Optional[str] = None, username: Optional[str] = None, 
                 config_file: str = "config/hue_config.json"):
        """
        Initialize HueClient.
        
        Args:
            bridge_ip: IP address of Hue Bridge (will discover if None)
            username: API username (will authenticate if None)
            config_file: Path to configuration file
        """
        self.bridge_ip = bridge_ip
        self.username = username
        self.config_file = config_file
        self.base_url = None
        
        # Load existing configuration
        self._load_config()
        
        # Discover bridge if needed
        if not self.bridge_ip:
            logger.info("Discovering Hue Bridge...")
            self.discover_bridge()
            self._save_config()
        
        # Authenticate if needed
        if not self.username:
            logger.info("Authenticating with Hue Bridge...")
            self.authenticate()
            self._save_config()
        
        self.base_url = f"http://{self.bridge_ip}/api/{self.username}"
        logger.info(f"Connected to Hue Bridge at {self.bridge_ip} with user {self.username}")
    
    def _load_config(self) -> None:
        """Load configuration from file."""
        try:
            with open(self.config_file, "r") as f:
                config = json.load(f)
                self.bridge_ip = config.get("bridge_ip")
                self.username = config.get("username")
                logger.debug(f"Loaded config from {self.config_file}")
        except (FileNotFoundError, json.JSONDecodeError) as e:
            logger.debug(f"Could not load config from {self.config_file}: {e}")
    
    def _save_config(self) -> None:
        """Save configuration to file."""
        try:
            import os
            os.makedirs(os.path.dirname(self.config_file), exist_ok=True)
            
            config = {
                "bridge_ip": self.bridge_ip,
                "username": self.username
            }
            with open(self.config_file, "w") as f:
                json.dump(config, f, indent=2)
            logger.debug(f"Saved config to {self.config_file}")
        except Exception as e:
            logger.error(f"Failed to save config to {self.config_file}: {e}")
    
    def discover_bridge(self) -> None:
        """
        Discover Hue Bridge IP address.
        
        Raises:
            HueDiscoveryError: If discovery fails
        """
        try:
            logger.debug("Attempting to discover Hue Bridge via discovery service")
            response = requests.get("https://discovery.meethue.com/", timeout=10)
            response.raise_for_status()
            bridges = response.json()
            
            if not bridges:
                raise HueDiscoveryError("No Hue Bridge found via discovery service")
            
            self.bridge_ip = bridges[0]["internalipaddress"]
            logger.info(f"Discovered bridge IP: {self.bridge_ip}")
            
        except requests.exceptions.RequestException as e:
            raise HueDiscoveryError(f"Failed to discover Hue Bridge: {e}")
        except (KeyError, IndexError) as e:
            raise HueDiscoveryError(f"Invalid discovery response format: {e}")
    
    def authenticate(self, max_attempts: int = 3) -> None:
        """
        Authenticate with Hue Bridge to get username.
        
        Args:
            max_attempts: Maximum number of authentication attempts
            
        Raises:
            HueAuthenticationError: If authentication fails
        """
        if not self.bridge_ip:
            raise HueAuthenticationError("Bridge IP not available for authentication")
        
        for attempt in range(max_attempts):
            try:
                print(f"\nPress the physical link button on your Hue Bridge now...")
                print(f"Attempt {attempt + 1} of {max_attempts}")
                input("Press Enter after pressing the button...")
                
                logger.debug(f"Authentication attempt {attempt + 1}")
                response = requests.post(
                    f"http://{self.bridge_ip}/api",
                    json={"devicetype": "hap_python_hue#homekit_bridge"},
                    timeout=10
                )
                response.raise_for_status()
                result = response.json()
                
                if not result:
                    raise HueAuthenticationError("Empty response from bridge")
                
                if "success" in result[0]:
                    self.username = result[0]["success"]["username"]
                    logger.info(f"Authentication successful. Username: {self.username}")
                    return
                elif "error" in result[0]:
                    error_type = result[0]["error"]["type"]
                    if error_type == 101:  # Link button not pressed
                        logger.warning("Link button not pressed, retrying...")
                        continue
                    else:
                        raise HueAuthenticationError(f"Authentication error: {result[0]['error']}")
                else:
                    raise HueAuthenticationError(f"Unexpected response: {result}")
                    
            except requests.exceptions.RequestException as e:
                logger.error(f"Network error during authentication: {e}")
                if attempt == max_attempts - 1:
                    raise HueAuthenticationError(f"Failed to authenticate after {max_attempts} attempts: {e}")
        
        raise HueAuthenticationError(f"Failed to authenticate after {max_attempts} attempts")
    
    def get_lights(self) -> List[Dict[str, Any]]:
        """
        Fetch list of all lights from Hue Bridge.
        
        Returns:
            List of light dictionaries with id, name, and state
            
        Raises:
            HueAPIError: If API call fails
        """
        try:
            logger.debug("Fetching lights from Hue Bridge")
            response = requests.get(f"{self.base_url}/lights", timeout=10)
            response.raise_for_status()
            lights_data = response.json()
            
            # Check for API errors in response
            if isinstance(lights_data, list) and lights_data and "error" in lights_data[0]:
                raise HueAPIError(f"Hue API error: {lights_data[0]['error']}")
            
            lights = []
            for light_id, data in lights_data.items():
                try:
                    light_info = {
                        "id": light_id,
                        "name": data["name"],
                        "state": data["state"]["on"],
                        "reachable": data["state"].get("reachable", True)
                    }
                    lights.append(light_info)
                    logger.debug(f"Found light: {light_info['name']} (ID: {light_id})")
                except KeyError as e:
                    logger.warning(f"Skipping light {light_id} due to missing data: {e}")
                    continue
            
            logger.info(f"Found {len(lights)} lights")
            return lights
            
        except requests.exceptions.RequestException as e:
            raise HueAPIError(f"Failed to fetch lights: {e}")
    
    def set_light_state(self, light_id: str, on_state: bool) -> bool:
        """
        Set the on/off state of a specific Hue light.
        
        Args:
            light_id: ID of the light
            on_state: True to turn on, False to turn off
            
        Returns:
            True if successful, False otherwise
        """
        try:
            logger.debug(f"Setting light {light_id} to {on_state}")
            response = requests.put(
                f"{self.base_url}/lights/{light_id}/state",
                json={"on": on_state},
                timeout=5
            )
            response.raise_for_status()
            
            result = response.json()
            if isinstance(result, list) and result and "error" in result[0]:
                logger.error(f"Error setting light {light_id} state: {result[0]['error']}")
                return False
            
            logger.debug(f"Successfully set light {light_id} to {on_state}")
            return True
            
        except requests.exceptions.RequestException as e:
            logger.error(f"Failed to set light {light_id} state to {on_state}: {e}")
            return False
    
    def get_light_state(self, light_id: str) -> Optional[bool]:
        """
        Get the current on/off state of a specific Hue light.
        
        Args:
            light_id: ID of the light
            
        Returns:
            True if on, False if off, None if error
        """
        try:
            logger.debug(f"Getting state for light {light_id}")
            response = requests.get(f"{self.base_url}/lights/{light_id}", timeout=5)
            response.raise_for_status()
            data = response.json()
            
            if isinstance(data, list) and data and "error" in data[0]:
                logger.error(f"Error getting light {light_id} state: {data[0]['error']}")
                return None
            
            state = data["state"]["on"]
            logger.debug(f"Light {light_id} state: {state}")
            return state
            
        except (requests.exceptions.RequestException, KeyError) as e:
            logger.error(f"Failed to get light {light_id} state: {e}")
            return None
    
    def test_connection(self) -> bool:
        """
        Test connection to Hue Bridge.
        
        Returns:
            True if connection is working, False otherwise
        """
        try:
            logger.debug("Testing connection to Hue Bridge")
            response = requests.get(f"{self.base_url}/config", timeout=5)
            response.raise_for_status()
            data = response.json()
            
            if isinstance(data, list) and data and "error" in data[0]:
                logger.error(f"Connection test failed: {data[0]['error']}")
                return False
            
            logger.info("Connection to Hue Bridge successful")
            return True
            
        except requests.exceptions.RequestException as e:
            logger.error(f"Connection test failed: {e}")
            return False

==================================================
File: /main.py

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
                 mp3_directory: Optional[str] = None, api_port: int = API_PORT):
        """
        Initialize the bridge application.
        
        Args:
            bridge_ip: Optional Hue Bridge IP address
            port: HomeKit server port
            poll_interval: State polling interval in seconds
            test_mode: Test mode ('hue', 'alexa', 'combined')
            mp3_directory: Directory containing MP3 files
            api_port: REST API server port
        """
        self.bridge_ip = bridge_ip
        self.homekit_port = port
        self.poll_interval = poll_interval
        self.test_mode = test_mode
        self.mp3_directory = mp3_directory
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
            
            # Use mock MP3 player on macOS for testing
            force_mock = sys.platform == 'darwin'
            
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
                for device in alexa_devices:
                    try:
                        alexa_accessory = create_alexa_accessory(
                            self.driver,
                            device,
                            self.alexa_device_manager
                        )
                        self.combined_bridge.add_alexa_accessory(alexa_accessory)
                        
                    except Exception as e:
                        logger.error(f"Error creating Alexa accessory for device '{device.name}': {e}")
            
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
        if self.test_mode == 'hue' or not self.alexa_device_manager:
            logger.info("Skipping REST API server initialization (Hue-only mode or no Alexa manager)")
            return True
            
        try:
            logger.info(f"Initializing REST API server on port {self.api_port}...")
            
            self.rest_api_server = RestAPIServer(
                alexa_device_manager=self.alexa_device_manager,
                port=self.api_port,
                host='127.0.0.1'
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
            api_port=args.api_port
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

==================================================
File: /rest_api_server.py

"""
REST API Server for MiLumoHomeKit
Provides HTTP endpoints for managing Alexa devices and MP3 files.
"""

import logging
import os
import threading
import json
from typing import Optional, Dict, Any
from pathlib import Path
import tempfile
import mimetypes

from flask import Flask, request, jsonify, send_file
from werkzeug.utils import secure_filename
from werkzeug.exceptions import BadRequest, NotFound, InternalServerError

logger = logging.getLogger(__name__)

class RestAPIServer:
    """REST API server for device and file management."""
    
    def __init__(self, alexa_device_manager, port: int = 8080, host: str = '127.0.0.1'):
        """
        Initialize the REST API server.
        
        Args:
            alexa_device_manager: AlexaDeviceManager instance
            port: Server port
            host: Server host
        """
        self.alexa_device_manager = alexa_device_manager
        self.port = port
        self.host = host
        self.app = Flask(__name__)
        self.server_thread = None
        self.running = False
        
        # Configure Flask
        self.app.config['MAX_CONTENT_LENGTH'] = 50 * 1024 * 1024  # 50MB max file size
        
        # Setup routes
        self._setup_routes()
        
        logger.info(f"REST API server initialized on {host}:{port}")
    
    def _setup_routes(self):
        """Setup all API routes."""
        
        # Health check
        @self.app.route('/health', methods=['GET'])
        def health_check():
            """Health check endpoint."""
            return jsonify({
                'status': 'healthy',
                'service': 'MiLumoHomeKit REST API',
                'version': '2.0.0'
            })
        
        # Device management endpoints
        @self.app.route('/alexa-devices', methods=['GET'])
        def get_alexa_devices():
            """Get all Alexa devices."""
            try:
                devices = self.alexa_device_manager.get_devices()
                device_list = [device.to_dict() for device in devices]
                
                return jsonify({
                    'success': True,
                    'devices': device_list,
                    'count': len(device_list)
                })
                
            except Exception as e:
                logger.error(f"Error getting devices: {e}")
                return jsonify({
                    'success': False,
                    'error': str(e)
                }), 500
        
        @self.app.route('/alexa-devices', methods=['POST'])
        def add_alexa_device():
            """Add a new Alexa device."""
            try:
                data = request.get_json()
                if not data:
                    raise BadRequest("JSON data required")
                
                # Validate required fields
                required_fields = ['name', 'type']
                for field in required_fields:
                    if field not in data:
                        raise BadRequest(f"Missing required field: {field}")
                
                device_type = str(data.get('type', '')).strip().lower()
                if device_type != 'group' and 'commands' not in data:
                    raise BadRequest("Missing required field: commands")
                
                # Add device
                success = self.alexa_device_manager.add_device(
                    name=data['name'],
                    device_type=data['type'],
                    commands=data.get('commands'),
                    members=data.get('members')
                )
                
                if success:
                    return jsonify({
                        'success': True,
                        'message': f"Device '{data['name']}' added successfully"
                    }), 201
                else:
                    return jsonify({
                        'success': False,
                        'error': f"Failed to add device '{data['name']}'"
                    }), 400
                    
            except BadRequest as e:
                return jsonify({
                    'success': False,
                    'error': str(e)
                }), 400
            except Exception as e:
                logger.error(f"Error adding device: {e}")
                return jsonify({
                    'success': False,
                    'error': str(e)
                }), 500
        
        @self.app.route('/alexa-devices/<device_name>', methods=['PUT'])
        def update_alexa_device(device_name):
            """Update an existing Alexa device."""
            try:
                data = request.get_json()
                if not data:
                    raise BadRequest("JSON data required")
                
                # Update device
                success = self.alexa_device_manager.update_device(
                    name=device_name,
                    device_type=data.get('type'),
                    commands=data.get('commands'),
                    members=data.get('members')
                )
                
                if success:
                    return jsonify({
                        'success': True,
                        'message': f"Device '{device_name}' updated successfully"
                    })
                else:
                    return jsonify({
                        'success': False,
                        'error': f"Device '{device_name}' not found or update failed"
                    }), 404
                    
            except BadRequest as e:
                return jsonify({
                    'success': False,
                    'error': str(e)
                }), 400
            except Exception as e:
                logger.error(f"Error updating device: {e}")
                return jsonify({
                    'success': False,
                    'error': str(e)
                }), 500
        
        @self.app.route('/alexa-devices/<device_name>', methods=['DELETE'])
        def delete_alexa_device(device_name):
            """Delete an Alexa device."""
            try:
                success = self.alexa_device_manager.remove_device(device_name)
                
                if success:
                    return jsonify({
                        'success': True,
                        'message': f"Device '{device_name}' deleted successfully"
                    })
                else:
                    return jsonify({
                        'success': False,
                        'error': f"Device '{device_name}' not found"
                    }), 404
                    
            except Exception as e:
                logger.error(f"Error deleting device: {e}")
                return jsonify({
                    'success': False,
                    'error': str(e)
                }), 500
        
        @self.app.route('/alexa-devices/<device_name>/command', methods=['POST'])
        def execute_device_command(device_name):
            """Execute a command for an Alexa device."""
            try:
                data = request.get_json()
                if not data or 'command' not in data:
                    raise BadRequest("JSON data with 'command' field required")
                
                command = data['command']
                success = self.alexa_device_manager.execute_alexa_command(device_name, command)
                
                if success:
                    return jsonify({
                        'success': True,
                        'message': f"Command '{command}' executed for device '{device_name}'"
                    })
                else:
                    return jsonify({
                        'success': False,
                        'error': f"Failed to execute command '{command}' for device '{device_name}'"
                    }), 400
                    
            except BadRequest as e:
                return jsonify({
                    'success': False,
                    'error': str(e)
                }), 400
            except Exception as e:
                logger.error(f"Error executing command: {e}")
                return jsonify({
                    'success': False,
                    'error': str(e)
                }), 500
        
        # MP3 file management endpoints
        @self.app.route('/mp3-files', methods=['GET'])
        def get_mp3_files():
            """Get list of MP3 files."""
            try:
                files = self.alexa_device_manager.list_mp3_files()
                
                return jsonify({
                    'success': True,
                    'files': files,
                    'count': len(files)
                })
                
            except Exception as e:
                logger.error(f"Error listing MP3 files: {e}")
                return jsonify({
                    'success': False,
                    'error': str(e)
                }), 500
        
        @self.app.route('/upload-mp3', methods=['POST'])
        def upload_mp3():
            """Upload an MP3 file."""
            try:
                if 'file' not in request.files:
                    raise BadRequest("No file provided")
                
                file = request.files['file']
                if file.filename == '':
                    raise BadRequest("No file selected")
                
                # Validate file type
                if not file.filename.lower().endswith('.mp3'):
                    raise BadRequest("Only MP3 files are allowed")
                
                # Secure filename
                filename = secure_filename(file.filename)
                if not filename:
                    raise BadRequest("Invalid filename")
                
                # Save file
                mp3_directory = Path(self.alexa_device_manager.mp3_directory)
                file_path = mp3_directory / filename
                
                # Check if file already exists
                if file_path.exists():
                    return jsonify({
                        'success': False,
                        'error': f"File '{filename}' already exists"
                    }), 409
                
                file.save(str(file_path))
                
                return jsonify({
                    'success': True,
                    'message': f"File '{filename}' uploaded successfully",
                    'filename': filename
                }), 201
                
            except BadRequest as e:
                return jsonify({
                    'success': False,
                    'error': str(e)
                }), 400
            except Exception as e:
                logger.error(f"Error uploading file: {e}")
                return jsonify({
                    'success': False,
                    'error': str(e)
                }), 500
        
        @self.app.route('/mp3-files/<filename>', methods=['DELETE'])
        def delete_mp3_file(filename):
            """Delete an MP3 file."""
            try:
                # Secure filename
                filename = secure_filename(filename)
                if not filename:
                    raise BadRequest("Invalid filename")
                
                mp3_directory = Path(self.alexa_device_manager.mp3_directory)
                file_path = mp3_directory / filename
                
                if not file_path.exists():
                    raise NotFound(f"File '{filename}' not found")
                
                file_path.unlink()
                
                return jsonify({
                    'success': True,
                    'message': f"File '{filename}' deleted successfully"
                })
                
            except NotFound as e:
                return jsonify({
                    'success': False,
                    'error': str(e)
                }), 404
            except Exception as e:
                logger.error(f"Error deleting file: {e}")
                return jsonify({
                    'success': False,
                    'error': str(e)
                }), 500
        
        @self.app.route('/mp3-files/<filename>', methods=['GET'])
        def download_mp3_file(filename):
            """Download an MP3 file."""
            try:
                # Secure filename
                filename = secure_filename(filename)
                if not filename:
                    raise BadRequest("Invalid filename")
                
                mp3_directory = Path(self.alexa_device_manager.mp3_directory)
                file_path = mp3_directory / filename
                
                if not file_path.exists():
                    raise NotFound(f"File '{filename}' not found")
                
                return send_file(
                    str(file_path),
                    as_attachment=True,
                    download_name=filename,
                    mimetype='audio/mpeg'
                )
                
            except NotFound as e:
                return jsonify({
                    'success': False,
                    'error': str(e)
                }), 404
            except Exception as e:
                logger.error(f"Error downloading file: {e}")
                return jsonify({
                    'success': False,
                    'error': str(e)
                }), 500
        
        # System management endpoints
        @self.app.route('/status', methods=['GET'])
        def get_system_status():
            """Get system status."""
            try:
                device_status = self.alexa_device_manager.get_status()
                
                return jsonify({
                    'success': True,
                    'status': {
                        'service': 'MiLumoHomeKit',
                        'version': '2.0.0',
                        'alexa_devices': device_status,
                        'api_server': {
                            'host': self.host,
                            'port': self.port,
                            'running': self.running
                        }
                    }
                })
                
            except Exception as e:
                logger.error(f"Error getting status: {e}")
                return jsonify({
                    'success': False,
                    'error': str(e)
                }), 500
        
        @self.app.route('/test-audio', methods=['POST'])
        def test_audio():
            """Test audio output."""
            try:
                data = request.get_json(silent=True) or {}
                test_file = data.get('file', 'angel_on.mp3')  # Default test file
                
                # Check if test file exists
                mp3_directory = Path(self.alexa_device_manager.mp3_directory)
                file_path = mp3_directory / test_file
                
                if not file_path.exists():
                    return jsonify({
                        'success': False,
                        'error': f"Test file '{test_file}' not found"
                    }), 404
                
                # Use MP3 player directly
                if self.alexa_device_manager.mp3_player:
                    success = self.alexa_device_manager.mp3_player.play_mp3(str(file_path))
                    
                    return jsonify({
                        'success': success,
                        'message': f"Audio test {'successful' if success else 'failed'}",
                        'file': test_file
                    })
                else:
                    return jsonify({
                        'success': False,
                        'error': "MP3 player not available"
                    }), 500
                    
            except Exception as e:
                logger.error(f"Error testing audio: {e}")
                return jsonify({
                    'success': False,
                    'error': str(e)
                }), 500
        
        # Error handlers
        @self.app.errorhandler(404)
        def not_found(error):
            return jsonify({
                'success': False,
                'error': 'Endpoint not found'
            }), 404
        
        @self.app.errorhandler(405)
        def method_not_allowed(error):
            return jsonify({
                'success': False,
                'error': 'Method not allowed'
            }), 405
        
        @self.app.errorhandler(500)
        def internal_error(error):
            return jsonify({
                'success': False,
                'error': 'Internal server error'
            }), 500
    
    def start(self):
        """Start the REST API server in a separate thread."""
        if self.running:
            logger.warning("REST API server is already running")
            return
        
        def run_server():
            try:
                logger.info(f"Starting REST API server on {self.host}:{self.port}")
                self.running = True
                self.app.run(
                    host=self.host,
                    port=self.port,
                    debug=False,
                    use_reloader=False,
                    threaded=True
                )
            except Exception as e:
                logger.error(f"Error running REST API server: {e}")
            finally:
                self.running = False
        
        self.server_thread = threading.Thread(target=run_server, daemon=True)
        self.server_thread.start()
        
        logger.info(f"REST API server started on thread {self.server_thread.name}")
    
    def stop(self):
        """Stop the REST API server."""
        if not self.running:
            logger.info("REST API server is not running")
            return
        
        logger.info("Stopping REST API server...")
        self.running = False
        
        # Note: Flask development server doesn't have a clean shutdown method
        # In production, we would use a proper WSGI server like Gunicorn
        
        if self.server_thread and self.server_thread.is_alive():
            self.server_thread.join(timeout=2)
        
        logger.info("REST API server stopped")
    
    def is_running(self) -> bool:
        """Check if the server is running."""
        return self.running

==================================================
