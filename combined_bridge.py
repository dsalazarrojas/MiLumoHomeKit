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
            logger.info(f"🔧 Combined Bridge: Adding Alexa accessory '{accessory.display_name}' to HomeKit bridge...")
            
            # Add to parent bridge
            self.add_accessory(accessory)
            
            # Track in our lists
            self.alexa_accessories.append(accessory)
            self.managed_accessories.append(accessory)
            
            logger.info(f"✅ Combined Bridge: Successfully added Alexa accessory '{accessory.display_name}' to bridge")
            logger.info(f"🎙️ Siri: '{accessory.display_name}' should now be visible in Home app and accessible via Siri")
            logger.info(f"📊 Bridge Status: Total accessories: {len(self.managed_accessories)} (Hue: {len(self.hue_accessories)}, Alexa: {len(self.alexa_accessories)})")
            
        except Exception as e:
            logger.error(f"❌ Combined Bridge: Error adding Alexa accessory '{accessory.display_name}': {e}")
            logger.error(f"🚫 Siri: '{accessory.display_name}' will NOT be accessible via Siri due to bridge addition error")
            raise
    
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