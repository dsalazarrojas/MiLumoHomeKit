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
File: /alexa_device_manager.py

"""
Alexa Device Manager for MiLumoHomeKit
Manages Alexa-controlled devices and their voice commands.
"""

import os
import logging
from typing import Dict, List, Any, Optional
from pathlib import Path
from dataclasses import dataclass, asdict
import threading
import time

from config_manager import ConfigManager
from mp3_player import MP3Player, create_mp3_player

logger = logging.getLogger(__name__)

@dataclass
class AlexaDevice:
    """Represents an Alexa-controlled device."""
    name: str
    type: str
    commands: Dict[str, str]
    
    def __post_init__(self):
        """Validate device data after initialization."""
        if not self.name:
            raise ValueError("Device name cannot be empty")
        
        if not self.type:
            raise ValueError("Device type cannot be empty")
        
        if not isinstance(self.commands, dict):
            raise ValueError("Commands must be a dictionary")
        
        if not self.commands:
            raise ValueError("Device must have at least one command")
        
        # Validate common commands exist
        valid_types = ['light', 'switch', 'tv', 'fan', 'outlet']
        if self.type not in valid_types:
            logger.warning(f"Device type '{self.type}' not in standard types: {valid_types}")
    
    def has_command(self, command: str) -> bool:
        """Check if the device has a specific command."""
        return command in self.commands
    
    def get_mp3_file(self, command: str) -> Optional[str]:
        """Get the MP3 file for a command."""
        return self.commands.get(command)
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary for JSON serialization."""
        return asdict(self)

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
                    device = AlexaDevice(
                        name=device_data['name'],
                        type=device_data['type'],
                        commands=device_data['commands']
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
    
    def add_device(self, name: str, device_type: str, commands: Dict[str, str]) -> bool:
        """
        Add a new Alexa device.
        
        Args:
            name: Device name
            device_type: Device type (light, switch, tv, etc.)
            commands: Dictionary mapping command names to MP3 files
            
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
                device = AlexaDevice(name=name, type=device_type, commands=commands)
                
                # Validate MP3 files exist
                missing_files = []
                for command, mp3_file in commands.items():
                    mp3_path = self.mp3_directory / mp3_file
                    if not mp3_path.exists():
                        missing_files.append(mp3_file)
                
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
    
    def update_device(self, name: str, device_type: str = None, 
                     commands: Dict[str, str] = None) -> bool:
        """
        Update an existing Alexa device.
        
        Args:
            name: Device name
            device_type: New device type (optional)
            commands: New commands dictionary (optional)
            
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
                    device.commands = commands
                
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

==================================================
