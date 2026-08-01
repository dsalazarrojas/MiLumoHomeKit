"""
Tuya IoT API client for MiLumoHomeKit.
Handles authentication, device listing, and device control.
Uses the official Tuya Cloud API signing mechanism.
"""

import hashlib
import hmac
import json
import logging
import time
from typing import Any, Dict, List, Optional

import requests

logger = logging.getLogger(__name__)


class TuyaClientError(Exception):
    pass


class TuyaAuthError(TuyaClientError):
    pass


class TuyaAPIError(TuyaClientError):
    pass


BASE_URLS = {
    "china": "https://openapi.tuyacn.com",
    "western_america": "https://openapi.tuyaus.com",
    "eastern_america": "https://openapi.tuyaus.com",
    "central_europe": "https://openapi.tuyaeu.com",
    "western_europe": "https://openapi.tuyaeu.com",
    "india": "https://openapi.tuyain.com",
}


def _content_sha256(body: Optional[Dict]) -> str:
    """SHA256 hex digest of the JSON body (with default separators), or of empty string."""
    raw = "" if body is None else json.dumps(body)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest().lower()


def _body_bytes(body: Optional[Dict]) -> bytes:
    """Serialize body as JSON with default separators (must match _content_sha256)."""
    return b"" if body is None else json.dumps(body).encode("utf-8")


def _string_to_sign(
    method: str, path: str, params: Optional[Dict] = None, body: Optional[Dict] = None
) -> str:
    parts = [
        method.upper(),
        _content_sha256(body),
        "",
        path,
    ]
    if params:
        sorted_keys = sorted(params.keys())
        query = "&".join(f"{k}={params[k]}" for k in sorted_keys)
        parts[-1] += "?" + query
    return "\n".join(parts)


def _calc_sign(message: str, secret: str) -> str:
    return hmac.new(
        secret.encode("utf-8"),
        message.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest().upper()


class TuyaClient:
    def __init__(
        self,
        access_id: str,
        access_secret: str,
        data_center: str = "western_america",
    ):
        self.access_id = access_id
        self.access_secret = access_secret
        self.base_url = BASE_URLS.get(data_center, BASE_URLS["western_america"])
        self.access_token: Optional[str] = None
        self.uid: Optional[str] = None
        self.token_expires_at: float = 0
        self.session = requests.Session()

    def _headers(self) -> Dict[str, str]:
        t = str(int(time.time() * 1000))
        headers = {
            "client_id": self.access_id,
            "sign_method": "HMAC-SHA256",
            "t": t,
        }
        if self.access_token:
            headers["access_token"] = self.access_token
        return headers

    def _is_token_valid(self) -> bool:
        return (
            self.access_token is not None
            and time.time() < self.token_expires_at - 60
        )

    def authenticate(self) -> None:
        method = "GET"
        path = "/v1.0/token"
        params = {"grant_type": "1"}
        string_to_sign = _string_to_sign(method, path, params)
        t = str(int(time.time() * 1000))
        message = self.access_id + t + string_to_sign
        sign = _calc_sign(message, self.access_secret)

        url = f"{self.base_url}{path}?grant_type=1"
        headers = {
            "client_id": self.access_id,
            "sign": sign,
            "sign_method": "HMAC-SHA256",
            "t": t,
        }

        try:
            logger.info("Authenticating with Tuya API...")
            resp = self.session.get(url, headers=headers, timeout=10)
            data = resp.json()
            if not data.get("success"):
                raise TuyaAuthError(
                    f"Auth failed: {data.get('msg', 'unknown error')}"
                )
            result = data["result"]
            self.access_token = result["access_token"]
            self.uid = result.get("uid", "")
            expire_secs = result.get("expire_time", 7200)
            self.token_expires_at = time.time() + expire_secs
            logger.info(
                f"Tuya auth successful (uid: {self.uid}, expires in {expire_secs}s)"
            )
        except requests.exceptions.RequestException as e:
            raise TuyaAuthError(f"Network error during auth: {e}")

    def _ensure_auth(self) -> None:
        if not self._is_token_valid():
            self.authenticate()

    def _request(
        self, method: str, path: str,
        params: Optional[Dict] = None, json_data: Optional[Dict] = None,
    ) -> Dict[str, Any]:
        self._ensure_auth()
        url = f"{self.base_url}{path}"

        string_to_sign = _string_to_sign(method, path, params, json_data)
        t = str(int(time.time() * 1000))
        message = self.access_id + self.access_token + t + string_to_sign
        sign = _calc_sign(message, self.access_secret)

        headers = {
            "client_id": self.access_id,
            "sign": sign,
            "sign_method": "HMAC-SHA256",
            "t": t,
            "access_token": self.access_token,
        }
        if json_data is not None:
            headers["Content-Type"] = "application/json"

        body_data = _body_bytes(json_data)
        content_type = "application/json" if body_data else None

        try:
            resp = self.session.request(
                method, url, headers=headers,
                params=params, data=body_data or None,
                timeout=10,
            )
            data = resp.json()
            if not data.get("success"):
                error_msg = data.get("msg", "unknown error")
                if "token" in error_msg.lower() or "sign" in error_msg.lower():
                    self.access_token = None
                    self._ensure_auth()
                    t2 = str(int(time.time() * 1000))
                    message2 = self.access_id + self.access_token + t2 + string_to_sign
                    sign2 = _calc_sign(message2, self.access_secret)
                    headers2 = headers.copy()
                    headers2["access_token"] = self.access_token
                    headers2["sign"] = sign2
                    headers2["t"] = t2
                    resp = self.session.request(
                        method, url, headers=headers2,
                        params=params, data=body_data or None,
                        timeout=10,
                    )
                    data = resp.json()
                    if not data.get("success"):
                        raise TuyaAPIError(
                            f"API error on retry: {data.get('msg', 'unknown error')}"
                        )
                else:
                    raise TuyaAPIError(f"API error: {error_msg}")
            return data.get("result", {})
        except requests.exceptions.RequestException as e:
            raise TuyaAPIError(f"Network error: {e}")

    def get_devices(self) -> List[Dict[str, Any]]:
        self._ensure_auth()
        result = self._request("GET", f"/v1.0/users/{self.uid}/devices")
        devices = result if isinstance(result, list) else result.get("devices", [])
        logger.info(f"Tuya: found {len(devices)} devices")
        for d in devices:
            logger.info(
                f"  - {d.get('name', '?')} (id: {d.get('id', '?')}, "
                f"category: {d.get('category', '?')})"
            )
        return devices

    def get_device_info(self, device_id: str) -> Dict[str, Any]:
        return self._request("GET", f"/v1.0/devices/{device_id}")

    def set_device_state(self, device_id: str, on: bool,
                         switch_code: str = "switch_led") -> bool:
        payload = {"commands": [{"code": switch_code, "value": on}]}
        self._request(
            "POST", f"/v1.0/devices/{device_id}/commands", json_data=payload
        )
        logger.info(
            f"Tuya: set device {device_id} ({switch_code}) "
            f"to {'ON' if on else 'OFF'} -> ok"
        )
        return True

    def get_device_state(self, device_id: str,
                         switch_code: str = "switch_led") -> Optional[bool]:
        info = self.get_device_info(device_id)
        status_list = info.get("status", info.get("properties", []))
        for item in status_list:
            code = item.get("code", "")
            if code == switch_code:
                return bool(item.get("value", False))
        if not switch_code.startswith("switch") or switch_code == "switch_led":
            for item in status_list:
                code = item.get("code", "")
                if code in ("switch_led", "switch", "switch_1"):
                    return bool(item.get("value", False))
        return None

    def get_ir_remotes(self, infrared_id: str) -> List[Dict[str, Any]]:
        """Return the remotes paired with a Tuya IR hub.

        Tuya IR hubs are not controlled with ordinary device datapoints.  The
        current Cloud API exposes paired remotes under the v2.0 infrared API.
        """
        result = self._request("GET", f"/v2.0/infrareds/{infrared_id}/remotes")
        return result if isinstance(result, list) else result.get("remotes", [])

    def get_ir_remote_keys(self, infrared_id: str, remote_id: str) -> Dict[str, Any]:
        """Return supported keys and whether the remote has separate power keys."""
        result = self._request(
            "GET", f"/v2.0/infrareds/{infrared_id}/remotes/{remote_id}/keys"
        )
        return result if isinstance(result, dict) else {}

    def send_ir_standard_command(
        self,
        infrared_id: str,
        remote_id: str,
        category_id: int,
        key: str,
        remote_index: Optional[int] = None,
    ) -> bool:
        """Send a standard key (for example ``Power``) to a paired remote."""
        payload: Dict[str, Any] = {"category_id": category_id, "key": key}
        if remote_index is not None:
            payload["remote_index"] = remote_index
        result = self._request(
            "POST",
            f"/v2.0/infrareds/{infrared_id}/remotes/{remote_id}/command",
            json_data=payload,
        )
        return result is True or (isinstance(result, dict) and result.get("result") is True)

    def send_ir_raw_command(
        self,
        infrared_id: str,
        remote_id: str,
        category_id: int,
        key: Optional[str] = None,
        key_id: Optional[int] = None,
    ) -> bool:
        """Send a learned/non-standard IR key to a paired remote."""
        payload: Dict[str, Any] = {"category_id": category_id}
        if key is not None:
            payload["key"] = key
        if key_id is not None:
            payload["key_id"] = key_id
        result = self._request(
            "POST",
            f"/v2.0/infrareds/{infrared_id}/remotes/{remote_id}/raw/command",
            json_data=payload,
        )
        return result is True or (isinstance(result, dict) and result.get("result") is True)
