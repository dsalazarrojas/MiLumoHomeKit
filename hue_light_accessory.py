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