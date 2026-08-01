"""Drivers for local, stateful devices exposed by MiLumo.

Drivers deliberately use small HTTP contracts so the Pi does not need to run
VLC or ShutdownScheduler itself.  Credentials belong in ``config/devices.json``
or environment-backed configuration, never in an Alexa endpoint cookie.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Optional

import requests


@dataclass
class DriverResult:
    success: bool
    state: Optional[bool] = None
    error: Optional[str] = None


class VLCDriver:
    """Control VLC's password-protected HTTP interface."""

    def __init__(self, config: Dict[str, Any], timeout: float = 5.0):
        self.base_url = str(config.get("url", "")).rstrip("/")
        self.password = config.get("password")
        self.timeout = timeout

    def set_power(self, on: bool) -> DriverResult:
        # ``pl_forceresume`` and ``pl_forcepause`` are idempotent; do not use
        # pl_pause because voice assistants can retry a request.
        command = "pl_forceresume" if on else "pl_forcepause"
        return self._request(command)

    def get_state(self) -> DriverResult:
        try:
            response = requests.get(
                f"{self.base_url}/requests/status.json",
                auth=("", self.password) if self.password else None,
                timeout=self.timeout,
            )
            response.raise_for_status()
            # VLC reports state as "playing", "paused", "stopped", etc.
            return DriverResult(True, response.json().get("state") == "playing")
        except (requests.RequestException, ValueError) as exc:
            return DriverResult(False, error=str(exc))

    def _request(self, command: str) -> DriverResult:
        try:
            response = requests.get(
                f"{self.base_url}/requests/status.json",
                params={"command": command},
                auth=("", self.password) if self.password else None,
                timeout=self.timeout,
            )
            response.raise_for_status()
            return self.get_state()
        except requests.RequestException as exc:
            return DriverResult(False, error=str(exc))


class ShutdownSchedulerDriver:
    """Call a local ShutdownScheduler HTTP action endpoint.

    The configured URL is intentionally the complete endpoint selected by the
    menubar app's *default action* setting.  Only ``off`` is destructive; an
    ``on`` request is a safe no-op unless a separate wake URL is configured.
    """

    def __init__(self, config: Dict[str, Any], timeout: float = 8.0):
        self.default_url = str(config.get("default_url") or config.get("url") or "")
        self.wake_url = str(config.get("wake_url") or "")
        self.token = config.get("token")
        self.timeout = timeout

    def get_health(self) -> DriverResult:
        status_url = str(config_value(self.default_url, self.wake_url) or "")
        if not status_url:
            return DriverResult(False, error="No ShutdownScheduler URL configured")
        # The documented contract exposes /status beside /off and /on.
        if status_url.endswith("/off") or status_url.endswith("/on"):
            status_url = status_url.rsplit("/", 1)[0] + "/status"
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        try:
            response = requests.get(status_url, headers=headers, timeout=self.timeout)
            response.raise_for_status()
            payload = response.json()
            active = bool(payload.get("currentOperation", {}).get("active", False))
            return DriverResult(True, state=active)
        except (requests.RequestException, ValueError) as exc:
            return DriverResult(False, error=str(exc))

    def set_power(self, on: bool) -> DriverResult:
        url = self.wake_url if on else self.default_url
        if not url:
            return DriverResult(True, state=on) if on else DriverResult(False, error="No default action URL configured")
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        try:
            response = requests.post(url, headers=headers, timeout=self.timeout)
            response.raise_for_status()
            return DriverResult(True, state=on)
        except requests.RequestException as exc:
            return DriverResult(False, error=str(exc))


def config_value(*values: str) -> Optional[str]:
    """Return the first non-empty string without duplicating URL fallback logic."""
    return next((value for value in values if value), None)
