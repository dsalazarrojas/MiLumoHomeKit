"""
Alexa Device Manager for MiLumoHomeKit
Manages Alexa-controlled devices and their voice commands.
"""

import os
import logging
import requests
from typing import Dict, List, Any, Optional, Union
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
    commands: Dict[str, Union[str, Dict[str, Any]]]
    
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
        
        # HTTP request settings
        self.http_timeout = 10  # seconds
        self.http_session = requests.Session()
        self.http_session.timeout = self.http_timeout
        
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
    
    def add_device(self, name: str, device_type: str, commands: Dict[str, Union[str, Dict[str, Any]]]) -> bool:
        """
        Add a new Alexa device.
        
        Args:
            name: Device name
            device_type: Device type (light, switch, tv, etc.)
            commands: Dictionary mapping command names to MP3 files or URL objects
            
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
                
                # Validate MP3 files exist (skip URL commands)
                missing_files = []
                for command, cmd_value in commands.items():
                    if isinstance(cmd_value, str):  # MP3 file
                        mp3_path = self.mp3_directory / cmd_value
                        if not mp3_path.exists():
                            missing_files.append(cmd_value)
                    elif isinstance(cmd_value, dict) and cmd_value.get('type') == 'url':
                        # URL command - validate URL format
                        url = cmd_value.get('url')
                        if not url or not isinstance(url, str):
                            logger.warning(f"Invalid URL command '{command}' for device '{name}'")
                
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
                     commands: Dict[str, Union[str, Dict[str, Any]]] = None) -> bool:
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
            True if command was executed successfully, False otherwise
        """
        try:
            with self._lock:
                logger.info(f"Device Manager: Looking up device '{device_name}' for command '{command}'")
                
                # Get device
                device = self.devices.get(device_name)
                if not device:
                    logger.error(f"Device Manager: Device '{device_name}' not found")
                    return False
                
                # Check if command exists
                if not device.has_command(command):
                    logger.error(f"Device Manager: Command '{command}' not found for device '{device_name}'")
                    return False
                
                # Handle URL commands
                if device.is_url_command(command):
                    logger.info(f"Device Manager: Executing URL command '{command}' for device '{device_name}'")
                    return self._execute_url_command(device_name, command, device.get_command_url(command))
                
                # Handle MP3 commands (existing logic)
                mp3_file = device.get_mp3_file(command)
                if not mp3_file:
                    logger.error(f"Device Manager: No MP3 file found for command '{command}' on device '{device_name}'")
                    return False
                
                logger.info(f"Device Manager: Found audio file '{mp3_file}' for command '{command}' on device '{device_name}'")
                
                # Build full path to MP3 file
                mp3_path = self.mp3_directory / mp3_file
                if not mp3_path.exists():
                    logger.error(f"Device Manager: Audio file not found at path: {mp3_path}")
                    return False
                
                logger.info(f"Device Manager: Audio file exists at: {mp3_path}")
                
                # Queue MP3 for playback
                if self.mp3_player:
                    logger.info(f"Device Manager: Sending audio file to MP3 player: {mp3_path}")
                    success = self.mp3_player.play_mp3(str(mp3_path))
                    if success:
                        logger.info(f"Device Manager: Successfully queued command '{command}' for device '{device_name}' -> {mp3_file}")
                    else:
                        logger.error(f"Device Manager: Failed to queue audio file: {mp3_path}")
                    return success
                else:
                    logger.error("Device Manager: MP3 player not initialized")
                    return False
                    
        except Exception as e:
            logger.error(f"Error executing command '{command}' for device '{device_name}': {e}")
            return False
    
    def _execute_url_command(self, device_name: str, command: str, url: str) -> bool:
        """
        Execute a URL command by making an HTTP request.
        
        Args:
            device_name: Name of the device
            command: Command being executed
            url: URL to call
            
        Returns:
            True if HTTP request was successful, False otherwise
        """
        try:
            logger.info(f"URL Command: Executing '{command}' for device '{device_name}' -> {url}")
            
            # Make HTTP GET request
            response = self.http_session.get(url, timeout=self.http_timeout)
            
            if response.status_code == 200:
                logger.info(f"URL Command: Successfully executed '{command}' for device '{device_name}' (HTTP {response.status_code})")
                logger.info(f"URL Command: Response body: {response.text[:200]}...")
                return True
            else:
                logger.warning(f"URL Command: '{command}' for device '{device_name}' returned HTTP {response.status_code}")
                logger.warning(f"URL Command: Response body: {response.text[:200]}...")
                return False
                
        except requests.exceptions.Timeout:
            logger.error(f"URL Command: Timeout executing '{command}' for device '{device_name}' (>{self.http_timeout}s) -> {url}")
            return False
        except requests.exceptions.ConnectionError:
            logger.error(f"URL Command: Connection error executing '{command}' for device '{device_name}' -> {url}")
            return False
        except Exception as e:
            logger.error(f"URL Command: Error executing '{command}' for device '{device_name}': {e}")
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
        
        for command, cmd_value in device.commands.items():
            if isinstance(cmd_value, str):  # MP3 file
                mp3_path = self.mp3_directory / cmd_value
                result[command] = mp3_path.exists()
            elif isinstance(cmd_value, dict) and cmd_value.get('type') == 'url':
                # URL commands are always "valid" (we can't easily check URL availability)
                result[command] = True
            else:
                result[command] = False
        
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
        
        # Close HTTP session
        if hasattr(self, 'http_session'):
            self.http_session.close()
        
        with self._lock:
            self.devices.clear()
        
        logger.info("Alexa device manager shutdown complete")