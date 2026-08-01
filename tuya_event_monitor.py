"""Polling-based Tuya event monitor and notification rules.

Tuya sensors such as vibration detectors commonly expose an event-like
datapoint rather than a switch datapoint.  This monitor deliberately watches
the latest device status and fires only when a configured value is entered.
That makes it suitable for latched values such as ``shock_state=vibration``
while avoiding a notification on bridge startup when the sensor is already
showing the event value.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


def _positive_float(value: Any, default: float) -> float:
    try:
        parsed = float(value)
        return parsed if parsed > 0 else default
    except (TypeError, ValueError):
        return default


class TuyaEventMonitor:
    """Monitor configured Tuya datapoints and dispatch automation actions."""

    def __init__(
        self,
        *,
        tuya_client: Any,
        config_path: Path,
        notification_manager: Optional[Any] = None,
        alexa_tts_manager: Optional[Any] = None,
    ):
        self.tuya_client = tuya_client
        self.config_path = Path(config_path)
        self.notification_manager = notification_manager
        self.alexa_tts_manager = alexa_tts_manager
        self.poll_interval_seconds = 5.0
        self.automations: List[Dict[str, Any]] = []
        self._previous_values: Dict[str, Any] = {}
        self._last_trigger_at: Dict[str, float] = {}
        self._stop = threading.Event()
        self._config_lock = threading.RLock()
        self._thread: Optional[threading.Thread] = None
        self._actions = ThreadPoolExecutor(max_workers=4, thread_name_prefix="tuya-action")
        self._load_config()

    def _load_config(self) -> None:
        if not self.config_path.exists():
            logger.info("No Tuya automation config found at %s", self.config_path)
            return
        try:
            with self.config_path.open(encoding="utf-8") as handle:
                config = json.load(handle)
            self.poll_interval_seconds = _positive_float(
                config.get("poll_interval_seconds", 5), 5.0
            )
            automations = config.get("automations", [])
            if not isinstance(automations, list):
                raise ValueError("'automations' must be a list")
            self.automations = [
                item for item in automations
                if isinstance(item, dict) and item.get("enabled", True)
            ]
            logger.info(
                "Loaded %d Tuya automation rule(s) (interval=%.1fs)",
                len(self.automations), self.poll_interval_seconds,
            )
        except Exception as exc:
            logger.error("Failed to load Tuya automation config %s: %s", self.config_path, exc)

    def start(self) -> None:
        if not self.automations:
            logger.info("Tuya event monitor has no enabled rules")
            return
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="tuya-event-monitor", daemon=True)
        self._thread.start()
        logger.info("Tuya event monitor started")

    def reload_config(self) -> None:
        """Reload rules saved by the admin API without restarting MiLumo."""
        with self._config_lock:
            self._previous_values.clear()
            self._last_trigger_at.clear()
            self._load_config()
        if self.automations and not (self._thread and self._thread.is_alive()):
            self.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        thread = self._thread
        if thread and thread.is_alive():
            thread.join(timeout=timeout)
        self._thread = None
        try:
            # ``cancel_futures`` is unavailable on Python 3.8, which is still
            # supported by MiLumo.
            self._actions.shutdown(wait=False, cancel_futures=True)
        except TypeError:  # pragma: no cover - Python 3.8 compatibility
            self._actions.shutdown(wait=False)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self._poll_once()
            except Exception:
                logger.exception("Tuya event monitor poll failed")
            self._stop.wait(self.poll_interval_seconds)

    def _poll_once(self) -> None:
        with self._config_lock:
            rules = list(self.automations)
        for index, rule in enumerate(rules):
            device_id = str(rule.get("device_id", "")).strip()
            datapoint = str(rule.get("datapoint", "")).strip()
            if not device_id or not datapoint:
                logger.warning("Skipping Tuya rule %s: device_id and datapoint are required", index)
                continue

            detail = self.tuya_client.get_device_info(device_id)
            status = detail.get("status", detail.get("properties", []))
            current = self._status_value(status, datapoint)
            key = str(rule.get("name") or f"{device_id}:{datapoint}")
            previous = self._previous_values.get(key, _MISSING)
            self._previous_values[key] = current

            # Establish the baseline without announcing an event already in
            # progress when the bridge starts.
            if previous is _MISSING:
                continue

            self._trigger_if_entered(rule, key, previous, current)

    def handle_status_report(self, device_id: str, status: Any) -> int:
        """Handle an event pushed by Tuya Message Service.

        Unlike polling, a pushed ``dp_report`` is itself evidence that the
        datapoint changed.  Therefore the first matching vibration report is
        allowed to trigger; we do not wait for a second message to establish
        a baseline as the poller does at startup.
        """
        triggered = 0
        device_id = str(device_id).strip()
        with self._config_lock:
            rules = list(self.automations)
        for rule in rules:
            if str(rule.get("device_id", "")).strip() != device_id:
                continue
            datapoint = str(rule.get("datapoint", "")).strip()
            current = self._status_value(status, datapoint)
            if current is None:
                continue
            key = str(rule.get("name") or f"{device_id}:{datapoint}")
            previous = self._previous_values.get(key, _MISSING)
            self._previous_values[key] = current
            if self._trigger_if_entered(rule, key, previous, current):
                triggered += 1
        return triggered

    def _trigger_if_entered(
        self, rule: Dict[str, Any], key: str, previous: Any, current: Any
    ) -> bool:
        expected = rule.get("value")
        if current != expected or previous == expected:
            return False

        now = time.monotonic()
        cooldown = _positive_float(rule.get("cooldown_seconds", 15), 15)
        if now - self._last_trigger_at.get(key, 0.0) < cooldown:
            logger.debug("Suppressing Tuya rule '%s' during cooldown", key)
            return False
        self._last_trigger_at[key] = now
        self._dispatch(rule, key)
        return True

    @staticmethod
    def _status_value(status: Any, datapoint: str) -> Any:
        if not isinstance(status, list):
            return None
        for item in status:
            if isinstance(item, dict) and str(item.get("code", "")) == datapoint:
                return item.get("value")
        return None

    def _dispatch(self, rule: Dict[str, Any], key: str) -> None:
        logger.info("Tuya automation triggered: %s", key)
        ntfy = rule.get("ntfy")
        if isinstance(ntfy, dict) and self.notification_manager:
            self._actions.submit(self._send_notification, ntfy, key)

        alexa = rule.get("alexa")
        if isinstance(alexa, dict) and self.alexa_tts_manager:
            self._actions.submit(self._speak, alexa, key)

    def _send_notification(self, config: Dict[str, Any], key: str) -> None:
        try:
            self.notification_manager.send(
                message=str(config.get("message", "")),
                title=config.get("title"),
                priority=config.get("priority"),
                tags=config.get("tags"),
                click_url=config.get("click_url"),
                attach_url=config.get("attach_url"),
                topic=config.get("topic"),
                server_url=config.get("server_url"),
                source=f"tuya_automation:{key}",
            )
        except Exception:
            logger.exception("Tuya automation ntfy action failed: %s", key)

    def _speak(self, config: Dict[str, Any], key: str) -> None:
        try:
            self.alexa_tts_manager.speak(
                text=str(config.get("text", "")),
                device=config.get("device"),
                language=config.get("language"),
            )
        except Exception:
            logger.exception("Tuya automation Alexa action failed: %s", key)


class _Missing:
    pass


_MISSING = _Missing()
