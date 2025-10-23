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