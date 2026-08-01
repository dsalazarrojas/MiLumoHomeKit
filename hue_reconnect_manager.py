"""
Background Hue bridge reconnection for MiLumoHomeKit.

When the Hue bridge is offline or flaky at startup (or later), combined mode
keeps Alexa/HomeKit/API up. This manager periodically:
  1. Rebuilds a HueClient when missing or unreachable
  2. Re-wires the client into REST + Alexa Smart Home handlers
  3. Adds any missing Hue HomeKit accessories once lights are discoverable
"""

from __future__ import annotations

import logging
import os
import threading
import time
from typing import Any, Callable, Dict, Optional

logger = logging.getLogger(__name__)


def _env_float(name: str, default: float) -> float:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
        return value if value > 0 else default
    except ValueError:
        logger.warning("Invalid %s=%r; using default %s", name, raw, default)
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = (os.environ.get(name) or "").strip().lower()
    if not raw:
        return default
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    logger.warning("Invalid %s=%r; using default %s", name, raw, default)
    return default


class HueReconnectManager:
    """Daemon thread that recovers Hue connectivity without restarting the process."""

    def __init__(
        self,
        reconcile: Callable[[], Dict[str, Any]],
        *,
        interval_seconds: Optional[float] = None,
        initial_delay_seconds: Optional[float] = None,
        enabled: Optional[bool] = None,
    ):
        self._reconcile = reconcile
        self.interval_seconds = (
            interval_seconds
            if interval_seconds is not None
            else _env_float("MILUMO_HUE_RECONNECT_INTERVAL_SECONDS", 60.0)
        )
        self.initial_delay_seconds = (
            initial_delay_seconds
            if initial_delay_seconds is not None
            else _env_float("MILUMO_HUE_RECONNECT_INITIAL_DELAY_SECONDS", 15.0)
        )
        self.enabled = enabled if enabled is not None else _env_bool("MILUMO_HUE_RECONNECT_ENABLED", True)
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._last_result: Dict[str, Any] = {"status": "not_started"}
        self._last_ok_at: Optional[float] = None
        self._ticks = 0
        self._recoveries = 0

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "enabled": self.enabled,
                "running": self.running,
                "interval_seconds": self.interval_seconds,
                "initial_delay_seconds": self.initial_delay_seconds,
                "ticks": self._ticks,
                "recoveries": self._recoveries,
                "last_ok_at": self._last_ok_at,
                "last_result": dict(self._last_result),
            }

    def start(self) -> None:
        if not self.enabled:
            logger.info("Hue reconnect manager disabled")
            return
        if self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run,
            name="hue-reconnect",
            daemon=True,
        )
        self._thread.start()
        logger.info(
            "Hue reconnect manager started (interval=%.0fs, initial_delay=%.0fs)",
            self.interval_seconds,
            self.initial_delay_seconds,
        )

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        thread = self._thread
        if thread and thread.is_alive():
            thread.join(timeout=timeout)
        self._thread = None
        logger.info("Hue reconnect manager stopped")

    def _run(self) -> None:
        if self._stop.wait(self.initial_delay_seconds):
            return
        while not self._stop.is_set():
            try:
                result = self._reconcile() or {"status": "unknown"}
            except Exception as exc:
                logger.error("Hue reconnect tick failed: %s", exc, exc_info=True)
                result = {"status": "error", "error": str(exc)}

            with self._lock:
                self._ticks += 1
                self._last_result = dict(result)
                status = str(result.get("status") or "")
                if status in {"ok", "client_recovered", "client_rebuilt", "accessories_added"}:
                    self._last_ok_at = time.time()
                if result.get("recovered"):
                    self._recoveries += 1

            if result.get("recovered") or result.get("added"):
                logger.info("Hue reconnect progress: %s", result)
            else:
                logger.debug("Hue reconnect tick: %s", result)

            self._stop.wait(self.interval_seconds)
