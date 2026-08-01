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
    from tuya_client import TuyaClient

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
        
        logger.info(f"HomeKit: Initialized Alexa accessory: {display_name} ({alexa_device.type})")
        
        # Validate commands during initialization
        self._validate_device_commands()
    
    def _validate_device_commands(self) -> None:
        """
        Validate that device commands are properly configured for HomeKit/Siri integration.
        """
        try:
            logger.info(f"HomeKit: Validating commands for device '{self.alexa_device.name}'")

            # Groups intentionally have no direct commands. Their on/off
            # requests are delegated to the device manager, which cascades
            # the command to each configured member.
            if self.alexa_device.is_group():
                logger.info(
                    f"HomeKit: Device '{self.alexa_device.name}' is a group; "
                    "member commands will be validated when executed"
                )
                return
            
            # Check for required commands (on/off for most device types)
            required_commands = ['on', 'off']
            missing_commands = []
            invalid_commands = []
            
            for command in required_commands:
                if self.alexa_device.tuya_device_id:
                    logger.info(
                        f"  Command '{command}': provided by Tuya device "
                        f"'{self.alexa_device.tuya_device_id}'"
                    )
                    continue
                if not self.alexa_device.has_command(command):
                    missing_commands.append(command)
                else:
                    # Validate command format
                    cmd_value = self.alexa_device.commands.get(command)
                    if isinstance(cmd_value, str):
                        # MP3 command - validate file will be accessible
                        logger.info(f"  Command '{command}': MP3 file '{cmd_value}'")
                    elif isinstance(cmd_value, dict) and cmd_value.get('type') in {'url', 'vlc', 'shutdown_scheduler'}:
                        # URL command - validate structure
                        url = cmd_value.get('url') or cmd_value.get('default_url')
                        if url and isinstance(url, str):
                            logger.info(f"  Command '{command}': URL '{url}'")
                        else:
                            invalid_commands.append(f"{command} (invalid URL structure)")
                    else:
                        invalid_commands.append(f"{command} (unknown format: {type(cmd_value)})")
            
            # Log validation results
            if missing_commands:
                logger.error(f"HomeKit: Device '{self.alexa_device.name}' missing required commands: {missing_commands}")
                logger.error(f"Siri: Device will NOT be accessible via Siri due to missing commands")
            
            if invalid_commands:
                logger.error(f"HomeKit: Device '{self.alexa_device.name}' has invalid commands: {invalid_commands}")
                logger.error(f"Siri: Device may not function properly in Siri due to invalid commands")
            
            if not missing_commands and not invalid_commands:
                logger.info(f"HomeKit: Device '{self.alexa_device.name}' commands validated successfully")
                logger.info(f"Siri: Device SHOULD be accessible via Siri and Home app")
            else:
                logger.warning(f"HomeKit: Device '{self.alexa_device.name}' has validation issues that may affect Siri integration")
            
        except Exception as e:
            logger.error(f"HomeKit: Error validating device '{self.alexa_device.name}' commands: {e}")
            logger.error(f"Siri: Device validation failed - Siri integration uncertain")
    
    def _execute_alexa_command(self, command: str) -> bool:
        """
        Execute a command for this device.
        Uses Tuya API directly if a tuya_device_id is configured,
        otherwise falls back to the Alexa audio/trigger path.
        """
        try:
            device = self.alexa_device
            tuya = self.device_manager.tuya_client

            # IR hubs use Tuya's v2.0 infrared API, not a switch datapoint.
            if tuya and device.tuya_ir_remote_id and device.tuya_ir_category_id is not None:
                key = device.tuya_ir_key_on if command == "on" else device.tuya_ir_key_off
                key_id = device.tuya_ir_key_id_on if command == "on" else device.tuya_ir_key_id_off
                if key is None and key_id is None:
                    logger.error(f"No Tuya IR key configured for '{device.name}'/{command}")
                    return False
                if device.tuya_ir_raw:
                    success = tuya.send_ir_raw_command(
                        device.tuya_device_id or "",
                        device.tuya_ir_remote_id,
                        device.tuya_ir_category_id,
                        key=str(key) if key is not None else None,
                        key_id=key_id,
                    )
                else:
                    success = tuya.send_ir_standard_command(
                        device.tuya_device_id or "",
                        device.tuya_ir_remote_id,
                        device.tuya_ir_category_id,
                        str(key),
                    )
                if success:
                    self.current_state = command == "on"
                return success

            # Direct Tuya API path
            if tuya and device.tuya_device_id:
                is_on = command == "on"
                logger.info(
                    f"HomeKit: sending '{command}' to Tuya device "
                    f"'{device.tuya_device_id}' ({device.tuya_switch_code})"
                )
                success = tuya.set_device_state(
                    device.tuya_device_id, is_on, device.tuya_switch_code
                )
                if success:
                    self.current_state = is_on
                return success

            # Legacy Alexa audio/trigger path
            success = self.device_manager.execute_alexa_command(
                device.name, command
            )

            if success:
                logger.info(f"HomeKit setting '{device.name}' to '{command}'")
            else:
                logger.error(f"Failed to execute command '{command}' for '{device.name}'")

            return success

        except Exception as e:
            logger.error(f"Error executing command '{command}': {e}")
            return False

    def _supports_command(self, command: str) -> bool:
        """Return whether HomeKit may forward a command to the manager."""
        return bool(
            self.alexa_device.has_command(command)
            or self.alexa_device.tuya_device_id
            or self.alexa_device.is_group()
        )

    def _get_current_state(self) -> bool:
        """Read Tuya state when available, otherwise use the local cache."""
        device = self.alexa_device
        tuya = self.device_manager.tuya_client
        if tuya and device.tuya_device_id and not device.tuya_ir_remote_id:
            try:
                state = tuya.get_device_state(device.tuya_device_id, device.tuya_switch_code)
                if state is not None:
                    self.current_state = state
            except Exception as exc:
                logger.warning("Unable to read Tuya state for '%s': %s", device.name, exc)
        return self.current_state
    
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
            if not self._supports_command(command):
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
        actual_state = self.device_manager.get_device_state(self.alexa_device.name)
        return self._get_current_state() if actual_state is None else actual_state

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
            if not self._supports_command(command):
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
        return self._get_current_state()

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
            if not self._supports_command(command):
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
        return 1 if self._get_current_state() else 0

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
    try:
        device_type = alexa_device.type.lower()
        display_name = alexa_device.name
        
        logger.info(f"HomeKit Factory: Creating accessory for '{display_name}' (type: {device_type})")
        
        # Log device command summary
        command_types = []
        for cmd, cmd_value in alexa_device.commands.items():
            if isinstance(cmd_value, str):
                command_types.append(f"{cmd}:MP3")
            elif isinstance(cmd_value, dict) and cmd_value.get('type') == 'url':
                command_types.append(f"{cmd}:URL")
            else:
                command_types.append(f"{cmd}:UNKNOWN")
        
        logger.info(f"HomeKit Factory: Device commands: {', '.join(command_types)}")
        
        # Create appropriate accessory type
        accessory = None
        if device_type in ['light', 'lamp', 'bulb']:
            logger.info(f"HomeKit Factory: Creating Lightbulb accessory for '{display_name}'")
            accessory = AlexaLightbulb(driver, display_name, alexa_device, device_manager, aid)
        elif device_type in ['tv', 'television']:
            logger.info(f"HomeKit Factory: Creating Television accessory for '{display_name}'")
            accessory = AlexaTelevision(driver, display_name, alexa_device, device_manager, aid)
        else:
            # Default to switch for unknown types
            logger.info(f"HomeKit Factory: Creating Switch accessory for '{display_name}' (unknown type: {device_type})")
            accessory = AlexaSwitch(driver, display_name, alexa_device, device_manager, aid)
        
        if accessory:
            logger.info(f"HomeKit Factory: Successfully created {accessory.__class__.__name__} for '{display_name}'")
            logger.info(f"Siri: Device '{display_name}' should now be available for Siri commands")
        else:
            logger.error(f"HomeKit Factory: Failed to create accessory for '{display_name}'")
            logger.error(f"Siri: Device '{display_name}' will NOT be available in Siri")
        
        return accessory
        
    except Exception as e:
        logger.error(f"HomeKit Factory: Exception creating accessory for '{alexa_device.name}': {e}")
        logger.error(f"Siri: Device '{alexa_device.name}' will NOT be available in Siri due to creation error")
        raise
