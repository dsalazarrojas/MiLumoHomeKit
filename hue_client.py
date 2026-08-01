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
        self._explicit_bridge_ip = bridge_ip
        self._explicit_username = username
        
        # Load existing configuration
        self._load_config()

        # If a saved/provided IP is temporarily unreachable (common with old bridges),
        # try rediscovery once, then fall back to the saved credentials for best-effort
        # use. Do not raise here just because a single probe timed out — callers can
        # still start Alexa/HomeKit and retry Hue operations at runtime.
        reachable = False
        if self.bridge_ip and self.username:
            self.base_url = f"http://{self.bridge_ip}/api/{self.username}"
            if self.test_connection():
                reachable = True
            else:
                saved_ip = self.bridge_ip
                saved_username = self.username
                if self._explicit_bridge_ip:
                    logger.warning(
                        f"Provided Hue Bridge IP {saved_ip} is not reachable right now; "
                        "keeping it for best-effort use"
                    )
                else:
                    logger.warning(
                        f"Saved Hue Bridge IP {saved_ip} is not reachable, attempting rediscovery"
                    )
                    try:
                        self.bridge_ip = None
                        self.base_url = None
                        self.discover_bridge()
                        self.username = saved_username
                        self.base_url = f"http://{self.bridge_ip}/api/{self.username}"
                        if self.test_connection():
                            reachable = True
                            self._save_config()
                        else:
                            logger.warning(
                                "Rediscovered Hue Bridge still not responding; "
                                f"falling back to saved IP {saved_ip}"
                            )
                            self.bridge_ip = saved_ip
                            self.username = saved_username
                            self.base_url = f"http://{self.bridge_ip}/api/{self.username}"
                    except HueDiscoveryError as exc:
                        logger.warning(
                            f"Hue rediscovery failed ({exc}); "
                            f"falling back to saved IP {saved_ip} for best-effort use"
                        )
                        self.bridge_ip = saved_ip
                        self.username = saved_username
                        self.base_url = f"http://{self.bridge_ip}/api/{self.username}"
        
        # Discover bridge if needed (first-time setup only — no saved IP)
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
        if reachable or self.test_connection():
            logger.info(f"Connected to Hue Bridge at {self.bridge_ip} with user {self.username}")
        else:
            logger.warning(
                f"Hue Bridge at {self.bridge_ip} configured but not responding; "
                "operations will retry at runtime"
            )
    
    def _load_config(self) -> None:
        """Load configuration from file."""
        try:
            with open(self.config_file, "r") as f:
                config = json.load(f)
                if not self.bridge_ip:
                    self.bridge_ip = config.get("bridge_ip")
                if not self.username:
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
