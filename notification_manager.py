"""
Notification Manager for MiLumoHomeKit
Sends push notifications via ntfy (https://ntfy.sh).
Supports title, priority, tags, and click actions.

Uses ntfy's JSON publish API so titles/messages with accents (ó, ñ, etc.)
are UTF-8 safe. HTTP headers like ``Title: Cupón`` often get mangled by
clients (iOS shows ``CupÃ³n`` or replacement characters).
"""

import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests

from audit_log import AuditLog

logger = logging.getLogger(__name__)

DEFAULT_PRIORITIES = ("min", "low", "default", "high", "max")
# ntfy JSON API wants numeric priority (1-5). String names in headers work,
# but JSON body with "high" is rejected as a bad request.
PRIORITY_TO_INT = {
    "min": 1,
    "low": 2,
    "default": 3,
    "high": 4,
    "max": 5,
    "1": 1,
    "2": 2,
    "3": 3,
    "4": 4,
    "5": 5,
}


class NotificationManager:
    def __init__(self, config_path: Optional[Path] = None, audit_log: Optional[AuditLog] = None):
        self.config_path = config_path or Path("config/notifications.json")
        self.audit_log = audit_log or AuditLog(self.config_path.parent)
        self.config: Dict[str, Any] = {
            "enabled": False,
            "server_url": "https://ntfy.sh",
            "topic": "",
            "default_priority": "default",
            "default_tags": [],
        }
        self._load_config()

    def _load_config(self) -> None:
        if not self.config_path.exists():
            self._save_config()
            logger.info("Created default notification config at %s", self.config_path)
            return
        try:
            with open(self.config_path) as f:
                loaded = json.load(f)
            self.config.update(loaded)
            logger.info(
                "Notification config loaded: enabled=%s server=%s topic=%s",
                self.config.get("enabled"),
                self.config.get("server_url"),
                self.config.get("topic", "")[:20] + ("..." if len(self.config.get("topic", "")) > 20 else ""),
            )
        except Exception as e:
            logger.error("Failed to load notification config: %s", e)

    def _save_config(self) -> None:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.config_path, "w") as f:
            json.dump(self.config, f, indent=2)
            f.write("\n")

    def is_enabled(self) -> bool:
        return bool(self.config.get("enabled")) and bool(self.config.get("topic"))

    def send(
        self,
        message: str,
        title: Optional[str] = None,
        priority: Optional[str] = None,
        tags: Optional[List[str]] = None,
        click_url: Optional[str] = None,
        attach_url: Optional[str] = None,
        source: str = "notification_manager",
        topic: Optional[str] = None,
        server_url: Optional[str] = None,
    ) -> bool:
        if not self.config.get("enabled"):
            logger.warning("Cannot send notification: notifications disabled")
            self.audit_log.record(
                "notification_skipped",
                success=False,
                source=source,
                reason="disabled",
                title=title,
                message=message,
            )
            return False

        # Per-call topic/server override falls back to the global config.
        topic = (topic or self.config.get("topic") or "").strip()
        if not topic:
            logger.warning("Cannot send notification: no topic configured")
            self.audit_log.record(
                "notification_skipped",
                success=False,
                source=source,
                reason="no_topic_configured",
                title=title,
                message=message,
            )
            return False

        server = (server_url or self.config.get("server_url") or "https://ntfy.sh").rstrip("/")
        # Publish as JSON to the server root so non-ASCII titles are not
        # stuffed into HTTP headers (which iOS ntfy mangles).
        url = server

        payload: Dict[str, Any] = {
            "topic": topic,
            "message": message,
        }
        if title:
            payload["title"] = title
        prio = str(priority or self.config.get("default_priority", "default")).lower()
        if prio in PRIORITY_TO_INT:
            payload["priority"] = PRIORITY_TO_INT[prio]
        elif isinstance(priority, int) and 1 <= priority <= 5:
            payload["priority"] = priority
        tags_list = tags or self.config.get("default_tags", [])
        if tags_list:
            payload["tags"] = [str(t) for t in tags_list]
        if click_url:
            payload["click"] = click_url
        if attach_url:
            payload["attach"] = attach_url

        try:
            resp = requests.post(
                url,
                data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                headers={"Content-Type": "application/json; charset=utf-8"},
                timeout=10,
            )
            resp.raise_for_status()
            logger.info("Notification sent: %s", title or "(no title)")
            self.audit_log.record(
                "notification_sent",
                success=True,
                source=source,
                title=title,
                message=message,
                priority=payload.get("priority"),
                tags=payload.get("tags", []),
            )
            return True
        except Exception as e:
            logger.error("Failed to send notification: %s", e)
            self.audit_log.record(
                "notification_failed",
                success=False,
                source=source,
                title=title,
                message=message,
                error=str(e),
            )
            return False

    def get_config(self) -> Dict[str, Any]:
        return dict(self.config)

    def recent(self, limit: int = 40) -> List[Dict[str, Any]]:
        """Return recent notification attempts (sent / failed / skipped) newest first."""
        limit = max(1, min(int(limit or 40), 200))
        # Over-fetch from the shared audit log, then keep only notification events.
        events = self.audit_log.recent(limit=max(limit * 5, 100))
        notification_events = {
            "notification_sent",
            "notification_failed",
            "notification_skipped",
        }
        return [entry for entry in events if entry.get("event") in notification_events][:limit]

    def update_config(self, updates: Dict[str, Any]) -> None:
        valid_keys = {"enabled", "server_url", "topic", "default_priority", "default_tags"}
        for key, value in updates.items():
            if key in valid_keys:
                if key == "default_tags" and isinstance(value, list):
                    self.config[key] = [str(t) for t in value]
                elif key == "enabled":
                    self.config[key] = bool(value)
                elif key in ("server_url", "topic", "default_priority"):
                    self.config[key] = str(value)
        self._save_config()
        logger.info("Notification config updated")
