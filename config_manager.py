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
from device_schema import validate_or_raise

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
        validate_or_raise(config)
        logger.debug("Devices configuration validation passed")
        return

    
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
