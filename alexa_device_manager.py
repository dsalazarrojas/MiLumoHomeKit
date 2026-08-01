"""
Alexa Device Manager for MiLumoHomeKit
Manages Alexa-controlled devices and their voice commands.
"""

import os
import logging
import requests
from typing import Dict, List, Any, Optional, Union, Set, Tuple, Callable, TYPE_CHECKING
from pathlib import Path
from dataclasses import dataclass, asdict, field
import threading
import time

from config_manager import ConfigManager
from mp3_player import MP3Player, create_mp3_player
from device_drivers import ShutdownSchedulerDriver, VLCDriver
from device_schema import validate_or_raise

if TYPE_CHECKING:
    from tuya_client import TuyaClient

logger = logging.getLogger(__name__)

@dataclass
class GroupMember:
    """Represents a member of a group device."""
    kind: str
    id: str

    @classmethod
    def from_raw(cls, raw: Union[str, Dict[str, Any], 'GroupMember']) -> Optional['GroupMember']:
        """Parse a raw member entry into a GroupMember."""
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
        """Normalize a list of raw members into GroupMember objects."""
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
    channels: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    members: List[GroupMember] = field(default_factory=list)
    tuya_device_id: Optional[str] = None
    tuya_switch_code: str = "switch_led"
    tuya_ir_remote_id: Optional[str] = None
    tuya_ir_category_id: Optional[int] = None
    tuya_ir_key_on: Optional[Union[str, int]] = None
    tuya_ir_key_off: Optional[Union[str, int]] = None
    tuya_ir_raw: bool = False
    tuya_ir_key_id_on: Optional[int] = None
    tuya_ir_key_id_off: Optional[int] = None
    alexa_exclude: bool = False
    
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

        if self.channels is None:
            self.channels = {}
        if not isinstance(self.channels, dict):
            raise ValueError("Channels must be a dictionary")
        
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
        
        if not self.is_group() and not self.commands and not self.tuya_device_id:
            raise ValueError("Device must have at least one command unless tuya_device_id is set")
        
        # Validate common commands exist for standard device types (excluding groups)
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

    def is_trigger_command(self, command: str) -> bool:
        """Check if a command is an Alexa trigger command."""
        cmd_value = self.commands.get(command)
        return isinstance(cmd_value, dict) and cmd_value.get('type') == 'alexa_trigger'

    def is_say_command(self, command: str) -> bool:
        """Check if a command is an Alexa TTS say command."""
        cmd_value = self.commands.get(command)
        return isinstance(cmd_value, dict) and cmd_value.get('type') == 'alexa_say'
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary for JSON serialization."""
        return asdict(self)
    
    def is_group(self) -> bool:
        """Determine if this device represents a group."""
        return self.type == 'group'

    def is_toggle_only(self) -> bool:
        """Whether on/off map to the same physical IR Power button."""
        if not self.tuya_ir_remote_id:
            return False
        same_key = (
            self.tuya_ir_key_on is not None
            and self.tuya_ir_key_off is not None
            and str(self.tuya_ir_key_on).casefold() == str(self.tuya_ir_key_off).casefold()
        )
        same_key_id = (
            self.tuya_ir_key_id_on is not None
            and self.tuya_ir_key_id_off is not None
            and self.tuya_ir_key_id_on == self.tuya_ir_key_id_off
        )
        return same_key or same_key_id

class AlexaDeviceManager:
    """Manages Alexa devices and command execution."""
    
    def __init__(self, config_manager: ConfigManager, mp3_directory: str = None, 
                 force_mock_player: bool = False,
                 tuya_client: Optional['TuyaClient'] = None):
        """
        Initialize the Alexa device manager.
        
        Args:
            config_manager: Configuration manager instance
            mp3_directory: Directory containing MP3 files
            force_mock_player: Force use of mock MP3 player for testing
            tuya_client: Optional TuyaClient for direct Tuya API control
        """
        self.config_manager = config_manager
        self.devices: Dict[str, AlexaDevice] = {}
        self.mp3_player: Optional[MP3Player] = None
        self.force_mock_player = force_mock_player
        self.tuya_client = tuya_client
        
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
        self.group_member_handlers: Dict[str, Callable[[str, GroupMember], bool]] = {}
        self.trigger_command_handler: Optional[Callable[[str, str, AlexaDevice], bool]] = None
        self.say_command_handler: Optional[Callable[[str, str, Dict[str, Any]], bool]] = None
        # State is persisted only in memory for non-pollable legacy devices.
        # Stateful drivers (VLC) override it through ``get_device_state``.
        self.device_states: Dict[str, bool] = {}
        self.channel_states: Dict[str, str] = {}
        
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
                        channels=device_data.get('channels', {}),
                        members=members,
                        tuya_device_id=device_data.get('tuya_device_id'),
                        tuya_switch_code=device_data.get('tuya_switch_code', 'switch_led'),
                        tuya_ir_remote_id=device_data.get('tuya_ir_remote_id'),
                        tuya_ir_category_id=device_data.get('tuya_ir_category_id'),
                        tuya_ir_key_on=device_data.get('tuya_ir_key_on'),
                        tuya_ir_key_off=device_data.get('tuya_ir_key_off'),
                        tuya_ir_raw=bool(device_data.get('tuya_ir_raw', False)),
                        tuya_ir_key_id_on=device_data.get('tuya_ir_key_id_on'),
                        tuya_ir_key_id_off=device_data.get('tuya_ir_key_id_off'),
                        alexa_exclude=bool(device_data.get('alexa_exclude', False)),
                    )
                    self.devices[device.name] = device
                    logger.debug(f"Loaded device: {device.name} ({device.type}){' [Tuya]' if device.tuya_device_id else ''}{' [Alexa excluded]' if device.alexa_exclude else ''}")
                    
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

    def register_group_member_handler(self, kind: str, handler: Callable[[str, GroupMember], bool]) -> None:
        """Register a custom handler for group members of a given kind."""
        if not kind or not callable(handler):
            logger.warning("Attempted to register invalid group handler")
            return
        normalized = kind.strip().lower()
        if not normalized:
            logger.warning("Attempted to register group handler with empty kind")
            return
        self.group_member_handlers[normalized] = handler
        logger.info(f"Registered group handler for kind '{normalized}'")

    def register_trigger_command_handler(self, handler: Callable[[str, str, AlexaDevice], bool]) -> None:
        """Register a callback to execute Alexa trigger commands."""
        if not callable(handler):
            logger.warning("Attempted to register invalid trigger command handler")
            return
        self.trigger_command_handler = handler
        logger.info("Registered Alexa trigger command handler")

    def register_say_command_handler(self, handler: Callable[[str, str, Dict[str, Any]], bool]) -> None:
        """Register a callback to execute Alexa TTS say commands."""
        if not callable(handler):
            logger.warning("Attempted to register invalid say command handler")
            return
        self.say_command_handler = handler
        logger.info("Registered Alexa say command handler")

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
        members: Optional[List[Any]] = None,
        channels: Optional[Dict[str, Dict[str, Any]]] = None,
        **tuya_fields: Any,
    ) -> bool:
        """
        Add a new Alexa device.
        
        Args:
            name: Device name
            device_type: Device type (light, switch, tv, etc.)
            commands: Dictionary mapping command names to MP3 files or URL objects
            members: Optional list of member names (for group devices)
            
        Returns:
            True if added successfully, False otherwise
        """
        try:
            with self._lock:
                # Check if device already exists
                if name in self.devices:
                    logger.warning(f"Device '{name}' already exists")
                    return False
                
                normalized_commands = commands or {}
                normalized_members = GroupMember.parse_list(members)

                candidate = {
                    'name': name,
                    'type': device_type,
                    'commands': normalized_commands,
                    'channels': channels or {},
                    'members': [
                        {'kind': member.kind, 'id': member.id}
                        for member in normalized_members
                    ],
                }
                candidate.update({key: value for key, value in tuya_fields.items() if value is not None})
                validate_or_raise({'alexa_devices': [*[
                    existing.to_dict() for existing in self.devices.values()
                ], candidate]})
                
                # Create and validate device
                device = AlexaDevice(
                    name=name,
                    type=device_type,
                    commands=normalized_commands,
                    channels=channels or {},
                    members=normalized_members,
                    **{key: value for key, value in tuya_fields.items() if value is not None},
                )
                
                # Validate MP3 files exist (skip URL commands)
                missing_files = []
                for command, cmd_value in normalized_commands.items():
                    if isinstance(cmd_value, str):  # MP3 file
                        mp3_path = self.mp3_directory / cmd_value
                        if not mp3_path.exists():
                            missing_files.append(cmd_value)
                    elif isinstance(cmd_value, dict) and cmd_value.get('type') == 'url':
                        # URL command - validate URL format
                        url = cmd_value.get('url')
                        if not url or not isinstance(url, str):
                            logger.warning(f"Invalid URL command '{command}' for device '{name}'")
                    elif isinstance(cmd_value, dict) and cmd_value.get('type') == 'alexa_trigger':
                        continue
                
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
        members: Optional[List[Any]] = None,
        channels: Optional[Dict[str, Dict[str, Any]]] = None,
        **tuya_fields: Any,
    ) -> bool:
        """
        Update an existing Alexa device.
        
        Args:
            name: Device name
            device_type: New device type (optional)
            commands: New commands dictionary (optional)
            members: New members list (optional, for groups)
            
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
                candidate = device.to_dict()
                if device_type is not None:
                    candidate['type'] = device_type
                if commands is not None:
                    candidate['commands'] = commands or {}
                if members is not None:
                    candidate['members'] = members
                if channels is not None:
                    candidate['channels'] = channels or {}
                candidate.update({key: value for key, value in tuya_fields.items() if value is not None})
                candidate_devices = [
                    candidate if existing is device else existing.to_dict()
                    for existing in self.devices.values()
                ]
                validate_or_raise({'alexa_devices': candidate_devices})

                # Apply only after the complete configuration validates.
                if device_type is not None:
                    device.type = device_type
                if commands is not None:
                    device.commands = commands or {}
                if members is not None:
                    device.members = GroupMember.parse_list(members)
                if channels is not None:
                    device.channels = channels or {}
                for key, value in tuya_fields.items():
                    if value is not None and hasattr(device, key):
                        setattr(device, key, value)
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
    
    def execute_alexa_command(
        self,
        device_name: str,
        command: str,
        message: Optional[str] = None,
    ) -> bool:
        """
        Execute an Alexa voice command for a device.
        
        Args:
            device_name: Name of the device
            command: Command to execute (e.g., 'on', 'off')
            message: Optional text overriding an alexa_say command's configured
                message. Other command types ignore this value.
            
        Returns:
            True if command was executed successfully, False otherwise
        """
        try:
            with self._lock:
                return self._execute_device_command(
                    device_name,
                    command,
                    visited=set(),
                    message=message,
                )
                    
        except Exception as e:
            logger.error(f"Error executing command '{command}' for device '{device_name}': {e}")
            return False

    def toggle_device(self, device_name: str) -> bool:
        """Press Power for a device explicitly configured with a shared IR key.

        A toggle is deliberately separate from on/off because MiLumo cannot
        know the appliance's resulting state without external feedback.
        """
        with self._lock:
            device = self.devices.get(device_name)
            if not device or not device.is_toggle_only():
                logger.warning("Device '%s' is not configured as toggle-only", device_name)
                return False
            success = self._execute_device_command(device_name, 'on', visited=set())
            if success:
                # _execute_device_command records ON for compatibility with
                # Alexa's absolute commands, but a blind toggle has no known state.
                self.device_states.pop(device_name, None)
            return success

    def resolve_channel(
        self,
        device_name: str,
        candidates: List[str],
    ) -> Optional[Tuple[str, Dict[str, Any]]]:
        """Resolve a ChannelController request by number, name, or alias."""
        with self._lock:
            device = self.devices.get(device_name)
            if not device:
                return None

            def normalize(value: Any) -> str:
                return ''.join(ch for ch in str(value).casefold() if ch.isalnum())

            wanted = {normalize(candidate) for candidate in candidates if normalize(candidate)}
            for key, config in device.channels.items():
                values = [key, config.get('name'), *(config.get('aliases') or [])]
                if wanted.intersection({normalize(value) for value in values if value is not None}):
                    return str(key), config
        return None

    def execute_channel(self, device_name: str, candidates: List[str]) -> Optional[Tuple[str, Dict[str, Any]]]:
        """Execute a configured channel URL and return the selected channel."""
        resolved = self.resolve_channel(device_name, candidates)
        if not resolved:
            logger.warning("No channel matched %s on device %s", candidates, device_name)
            return None
        key, config = resolved
        url = str(config.get('url') or '').strip()
        success = self._execute_url_command(
            device_name,
            f"channel:{key}",
            url,
            headers=config.get('headers') if isinstance(config.get('headers'), dict) else None,
        )
        if not success:
            return None
        self.channel_states[device_name] = key
        return key, config

    def execute_channel_step(self, device_name: str, step: int) -> Optional[Tuple[str, Dict[str, Any]]]:
        """Move to the next/previous configured channel in numeric order."""
        with self._lock:
            device = self.devices.get(device_name)
            if not device or not device.channels:
                return None
            ordered = sorted(device.channels.items(), key=lambda item: (float(item[0]) if str(item[0]).replace('.', '', 1).isdigit() else float('inf'), str(item[0])))
            keys = [str(key) for key, _config in ordered]
            current = self.channel_states.get(device_name)
            if current in keys:
                current_index = keys.index(current)
            else:
                # With no prior selection, next/previous should choose the
                # first/last configured channel respectively.
                current_index = -1 if step > 0 else len(keys)
            next_index = (current_index + (1 if step > 0 else -1)) % len(keys)
            target = keys[next_index]
        return self.execute_channel(device_name, [target])
    
    def _execute_device_command(
        self,
        device_name: str,
        command: str,
        visited: Set[str],
        message: Optional[str] = None,
    ) -> bool:
        """
        Internal helper to execute a command for a specific device with cycle detection.
        """
        logger.info(f"Device Manager: Looking up device '{device_name}' for command '{command}'")
        
        if device_name in visited:
            logger.error(f"Device Manager: Detected circular group reference while resolving '{device_name}'")
            return False
        
        visited.add(device_name)
        
        device = self.devices.get(device_name)
        if not device:
            logger.error(f"Device Manager: Device '{device_name}' not found")
            return False
        
        # Direct command found on device (MP3 or URL)
        if device.has_command(command):
            cmd_value = device.commands.get(command)
            if isinstance(cmd_value, dict) and cmd_value.get('type') in {'vlc', 'shutdown_scheduler'}:
                return self._execute_driver_command(device_name, command, cmd_value)
            if device.is_url_command(command):
                logger.info(f"Device Manager: Executing URL command '{command}' for device '{device_name}'")
                success = self._execute_url_command(device_name, command, device.get_command_url(command))
                if success and command in {'on', 'off'}:
                    self.device_states[device_name] = command == 'on'
                return success

            if device.is_trigger_command(command):
                logger.info(f"Device Manager: Executing Alexa trigger command '{command}' for device '{device_name}'")
                if self.trigger_command_handler:
                    success = self.trigger_command_handler(device_name, command, device)
                    if success and command in {'on', 'off'}:
                        self.device_states[device_name] = command == 'on'
                    return success
                logger.error("Device Manager: No Alexa trigger command handler is registered")
                return False

            if device.is_say_command(command):
                logger.info(f"Device Manager: Executing Alexa say command '{command}' for device '{device_name}'")
                if self.say_command_handler:
                    cmd_value = device.commands.get(command)
                    if message is not None and isinstance(cmd_value, dict):
                        cmd_value = {**cmd_value, 'message': message}
                    success = self.say_command_handler(device_name, command, cmd_value)
                    if success and command in {'on', 'off'}:
                        self.device_states[device_name] = command == 'on'
                    return success
                logger.error("Device Manager: No Alexa say command handler is registered")
                return False
            
            mp3_file = device.get_mp3_file(command)
            if not mp3_file:
                logger.error(f"Device Manager: No MP3 file found for command '{command}' on device '{device_name}'")
                return False
            
            logger.info(f"Device Manager: Found audio file '{mp3_file}' for command '{command}' on device '{device_name}'")
            mp3_path = self.mp3_directory / mp3_file
            if not mp3_path.exists():
                logger.error(f"Device Manager: Audio file not found at path: {mp3_path}")
                return False
            
            logger.info(f"Device Manager: Audio file exists at: {mp3_path}")
            if self.mp3_player:
                logger.info(f"Device Manager: Sending audio file to MP3 player: {mp3_path}")
                success = self.mp3_player.play_mp3(str(mp3_path))
                if success:
                    logger.info(f"Device Manager: Successfully queued command '{command}' for device '{device_name}' -> {mp3_file}")
                else:
                    logger.error(f"Device Manager: Failed to queue audio file: {mp3_path}")
                if success and command in {'on', 'off'}:
                    self.device_states[device_name] = command == 'on'
                return success
            
            logger.error("Device Manager: MP3 player not initialized")
            return False
        
        # Fall back to group handling
        if device.is_group():
            return self._execute_group_command(device, command, visited)

        # Tuya direct path: handle on/off via Tuya API even without explicit commands
        if command in {'on', 'off'} and self.tuya_client and (device.tuya_device_id or device.tuya_ir_remote_id):
            logger.info(f"Device Manager: Executing Tuya command '{command}' for device '{device_name}'")
            is_on = command == "on"
            if device.tuya_ir_remote_id and device.tuya_ir_category_id is not None:
                key = device.tuya_ir_key_on if is_on else device.tuya_ir_key_off
                key_id = device.tuya_ir_key_id_on if is_on else device.tuya_ir_key_id_off
                if key is None and key_id is None:
                    logger.error(f"No Tuya IR key configured for '{device_name}'/{command}")
                    return False
                if device.tuya_ir_raw:
                    success = self.tuya_client.send_ir_raw_command(
                        device.tuya_device_id or "",
                        device.tuya_ir_remote_id,
                        device.tuya_ir_category_id,
                        key=str(key) if key is not None else None,
                        key_id=key_id,
                    )
                else:
                    success = self.tuya_client.send_ir_standard_command(
                        device.tuya_device_id or "",
                        device.tuya_ir_remote_id,
                        device.tuya_ir_category_id,
                        str(key),
                    )
            elif device.tuya_device_id:
                logger.info(f"Device Manager: sending '{command}' to Tuya device '{device.tuya_device_id}' ({device.tuya_switch_code})")
                success = self.tuya_client.set_device_state(
                    device.tuya_device_id, is_on, device.tuya_switch_code
                )
            else:
                logger.error(f"Device Manager: No Tuya configuration for device '{device_name}'")
                return False
            if success:
                self.device_states[device_name] = is_on
            return success
        
        logger.error(f"Device Manager: Command '{command}' not found for device '{device_name}'")
        return False

    def _execute_driver_command(self, device_name: str, command: str, config: Dict[str, Any]) -> bool:
        if command not in {'on', 'off'}:
            logger.error("Driver command '%s' for '%s' must be on or off", command, device_name)
            return False
        driver = VLCDriver(config) if config.get('type') == 'vlc' else ShutdownSchedulerDriver(config)
        result = driver.set_power(command == 'on')
        if result.success:
            self.device_states[device_name] = result.state if result.state is not None else command == 'on'
        else:
            logger.error("Driver command failed for '%s': %s", device_name, result.error)
        return result.success

    def get_device_state(self, device_name: str) -> Optional[bool]:
        """Return power state for Alexa ReportState / HomeKit.

        Known devices never return ``None`` when we can answer with a
        conservative value: Alexa treats ``None`` as ENDPOINT_UNREACHABLE and
        tells the user to "connect" the device first.

        Priority:
        1. Live VLC status when configured
        2. Live URL probe (ShutdownScheduler-style ``/status`` next to ``/on``)
        3. Last commanded state
        4. ``False`` (OFF) for known devices with no signal yet
        """
        with self._lock:
            device = self.devices.get(device_name)
            if not device:
                return None
            commands = dict(device.commands)
            cached = self.device_states.get(device_name)

        tuya_client = getattr(self, 'tuya_client', None)
        if tuya_client and device.tuya_device_id and not device.tuya_ir_remote_id:
            try:
                state = tuya_client.get_device_state(
                    device.tuya_device_id,
                    device.tuya_switch_code,
                )
                if state is not None:
                    with self._lock:
                        self.device_states[device_name] = bool(state)
                    return bool(state)
            except Exception as exc:
                logger.warning("Unable to read live Tuya state for '%s': %s", device_name, exc)

        for value in commands.values():
            if isinstance(value, dict) and value.get('type') == 'vlc':
                result = VLCDriver(value).get_state()
                if result.success:
                    with self._lock:
                        self.device_states[device_name] = bool(result.state)
                    return bool(result.state)
                # Fall through to cache / OFF rather than unreachable.
                return bool(cached) if cached is not None else False

        probe_url = self._status_probe_url(commands)
        if probe_url:
            reachable = self._probe_url_reachable(probe_url)
            if reachable is not None:
                with self._lock:
                    self.device_states[device_name] = reachable
                return reachable

        if cached is not None:
            return bool(cached)
        # Known device, never commanded since restart: report OFF so Alexa
        # still gets a successful StateReport instead of "connect first".
        return False

    def _status_probe_url(self, commands: Dict[str, Any]) -> Optional[str]:
        """Derive a safe GET status URL from on/off URL commands.

        Only rewrites ``.../on`` or ``.../off`` → ``.../status`` so we never
        probe by firing a side-effecting power URL.
        """
        for command in ('on', 'off'):
            value = commands.get(command)
            if not isinstance(value, dict) or value.get('type') != 'url':
                continue
            url = str(value.get('url') or '').strip()
            if not url:
                continue
            if url.endswith('/on') or url.endswith('/off'):
                return url.rsplit('/', 1)[0] + '/status'
        return None

    def _probe_url_reachable(self, url: str) -> Optional[bool]:
        """Return True if host answers, False if connection fails, None on soft errors."""
        try:
            response = self.http_session.get(url, timeout=min(self.http_timeout, 3.0))
            # Any HTTP response means the Mac/service is up → treat as ON.
            if response.status_code < 500:
                return True
            logger.warning("State probe for %s returned HTTP %s", url, response.status_code)
            return False
        except requests.exceptions.Timeout:
            logger.info("State probe timeout for %s", url)
            return False
        except requests.exceptions.ConnectionError:
            logger.info("State probe connection failed for %s", url)
            return False
        except Exception as exc:
            logger.warning("State probe error for %s: %s", url, exc)
            return None

    def get_device_health(self, device_name: str) -> Dict[str, Any]:
        """Return a driver-aware health record for the setup checklist."""
        with self._lock:
            device = self.devices.get(device_name)
            if not device:
                return {'available': False, 'error': 'Device not found'}
            for value in device.commands.values():
                if isinstance(value, dict) and value.get('type') == 'vlc':
                    result = VLCDriver(value).get_state()
                    return {'available': result.success, 'state': result.state, 'driver': 'vlc', 'error': result.error}
                if isinstance(value, dict) and value.get('type') == 'shutdown_scheduler':
                    result = ShutdownSchedulerDriver(value).get_health()
                    return {'available': result.success, 'driver': 'shutdown_scheduler', 'state': result.state, 'error': result.error}
            return {'available': True, 'driver': 'legacy', 'state': self.device_states.get(device_name)}
    
    def _execute_group_command(self, device: AlexaDevice, command: str, visited: Set[str]) -> bool:
        """
        Execute a command for a group by cascading to member devices.
        """
        if not device.members:
            logger.warning(f"Group '{device.name}' has no members to execute command '{command}'")
            return False
        
        member_summary = [f"{member.kind}:{member.id}" for member in device.members]
        logger.info(f"Group Command: Executing '{command}' for group '{device.name}' with members {member_summary}")
        results: List[Tuple[str, bool]] = []
        
        for member in device.members:
            member_kind = (member.kind or 'rest').lower()
            member_id = member.id

            if member_kind in ('rest', 'group', 'alexa', 'milumo'):
                if member_id == device.name:
                    logger.warning(f"Group '{device.name}' references itself; skipping to avoid recursion")
                    continue
                child_visited = set(visited)
                success = self._execute_device_command(member_id, command, child_visited)
                results.append((member_id, success))
                continue

            handler = self.group_member_handlers.get(member_kind)
            if handler:
                try:
                    success = handler(command, member)
                    results.append((f"{member_kind}:{member_id}", success))
                except Exception as exc:
                    logger.error(f"Group handler for kind '{member_kind}' failed on member '{member_id}': {exc}")
                    results.append((f"{member_kind}:{member_id}", False))
            else:
                logger.warning(f"No handler registered for group member kind '{member_kind}' in group '{device.name}'")
                results.append((f"{member_kind}:{member_id}", False))
        
        if not results:
            logger.warning(f"Group '{device.name}' could not execute '{command}' because no valid members were processed")
            return False
        
        failed_members = [name for name, success in results if not success]
        if failed_members:
            logger.warning(f"Group '{device.name}' partial failure executing '{command}' for members: {failed_members}")
            return False
        
        logger.info(f"Group '{device.name}' successfully executed '{command}' across {len(results)} members")
        return True
    
    def _execute_url_command(self, device_name: str, command: str, url: str, headers: Optional[Dict[str, str]] = None) -> bool:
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
            response = self.http_session.get(url, headers=headers or {}, timeout=self.http_timeout)
            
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
            elif isinstance(cmd_value, dict) and cmd_value.get('type') == 'alexa_trigger':
                result[command] = self.trigger_command_handler is not None
            elif isinstance(cmd_value, dict) and cmd_value.get('type') == 'alexa_say':
                result[command] = self.say_command_handler is not None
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
