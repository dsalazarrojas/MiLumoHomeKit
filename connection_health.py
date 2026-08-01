"""
Unified connection health for MiLumoHomeKit admin UI and proactive ntfy alerts.

Surfaces Hue, Tuya, Alexa TTS cookie, Alexa event gateway, notifications, and
optional Hue reconnect status in one snapshot. A background watchdog re-checks
periodically and notifies only when an issue is new or reappears after recovery.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

UTC = timezone.utc


def _env_float(name: str, default: float) -> float:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
        return value if value > 0 else default
    except ValueError:
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = (os.environ.get(name) or "").strip().lower()
    if not raw:
        return default
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    return default


def _iso(ts: Optional[float]) -> Optional[str]:
    if ts is None:
        return None
    return datetime.fromtimestamp(ts, UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class ConnectionHealthService:
    """Build connection snapshots and optionally notify via ntfy."""

    # Amazon cookies often last weeks; warn before they typically break.
    TTS_COOKIE_WARN_DAYS = 20
    TTS_COOKIE_CRITICAL_DAYS = 28

    def __init__(
        self,
        *,
        snapshot_provider: Callable[[], Dict[str, Any]],
        notification_sender: Optional[Callable[..., bool]] = None,
        admin_url: Optional[str] = None,
        interval_seconds: Optional[float] = None,
        initial_delay_seconds: Optional[float] = None,
        enabled: Optional[bool] = None,
        realert_seconds: Optional[float] = None,
    ):
        self._snapshot_provider = snapshot_provider
        self._notification_sender = notification_sender
        self.admin_url = (
            admin_url
            or os.environ.get("MILUMO_PUBLIC_ADMIN_URL", "").strip()
            or "http://raspberrypi.local:8081/"
        )
        self.interval_seconds = (
            interval_seconds
            if interval_seconds is not None
            else _env_float("MILUMO_HEALTH_WATCHDOG_INTERVAL_SECONDS", 300.0)
        )
        self.initial_delay_seconds = (
            initial_delay_seconds
            if initial_delay_seconds is not None
            else _env_float("MILUMO_HEALTH_WATCHDOG_INITIAL_DELAY_SECONDS", 45.0)
        )
        self.enabled = (
            enabled
            if enabled is not None
            else _env_bool("MILUMO_HEALTH_WATCHDOG_ENABLED", True)
        )
        self.realert_seconds = (
            realert_seconds
            if realert_seconds is not None
            else _env_float("MILUMO_HEALTH_REALERT_SECONDS", 86400.0)
        )
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._last_snapshot: Dict[str, Any] = {}
        self._open_issues: Dict[str, Dict[str, Any]] = {}
        self._last_alert_at: Dict[str, float] = {}
        self._ticks = 0

    def get_snapshot(self, *, refresh: bool = True) -> Dict[str, Any]:
        if refresh:
            try:
                snap = self._snapshot_provider() or {}
            except Exception as exc:
                logger.error("Connection health snapshot failed: %s", exc)
                snap = {
                    "success": False,
                    "error": str(exc),
                    "overall": "error",
                    "services": {},
                    "issues": [
                        {
                            "id": "snapshot_error",
                            "severity": "critical",
                            "title": "Health snapshot failed",
                            "detail": str(exc),
                            "action": "Check milumohomekit logs on the Pi",
                        }
                    ],
                }
            snap.setdefault("generated_at", _iso(time.time()))
            snap.setdefault("admin_url", self.admin_url)
            with self._lock:
                self._last_snapshot = snap
            return snap
        with self._lock:
            return dict(self._last_snapshot) if self._last_snapshot else self.get_snapshot(refresh=True)

    def get_watchdog_status(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "enabled": self.enabled,
                "running": bool(self._thread and self._thread.is_alive()),
                "interval_seconds": self.interval_seconds,
                "initial_delay_seconds": self.initial_delay_seconds,
                "realert_seconds": self.realert_seconds,
                "ticks": self._ticks,
                "open_issue_ids": list(self._open_issues.keys()),
                "last_alert_ids": list(self._last_alert_at.keys()),
            }

    def start(self) -> None:
        if not self.enabled:
            logger.info("Connection health watchdog disabled")
            return
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run,
            name="connection-health",
            daemon=True,
        )
        self._thread.start()
        logger.info(
            "Connection health watchdog started (interval=%.0fs, initial_delay=%.0fs)",
            self.interval_seconds,
            self.initial_delay_seconds,
        )

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        thread = self._thread
        if thread and thread.is_alive():
            thread.join(timeout=timeout)
        self._thread = None

    def _run(self) -> None:
        if self._stop.wait(self.initial_delay_seconds):
            return
        while not self._stop.is_set():
            try:
                self.check_and_notify()
            except Exception as exc:
                logger.error("Health watchdog tick failed: %s", exc, exc_info=True)
            self._stop.wait(self.interval_seconds)

    def check_and_notify(self) -> Dict[str, Any]:
        snap = self.get_snapshot(refresh=True)
        issues = list(snap.get("issues") or [])
        now = time.time()
        current_ids = {str(i.get("id")) for i in issues if i.get("id")}

        with self._lock:
            self._ticks += 1
            # Clear recovered issues
            for issue_id in list(self._open_issues.keys()):
                if issue_id not in current_ids:
                    recovered = self._open_issues.pop(issue_id, {})
                    self._last_alert_at.pop(issue_id, None)
                    title = recovered.get("title") or issue_id
                    self._send_notification(
                        title=f"MiLumo recovered: {title}",
                        message=recovered.get("detail") or "Issue cleared.",
                        priority="default",
                        tags=["white_check_mark", "milumo"],
                    )

            for issue in issues:
                issue_id = str(issue.get("id") or "")
                if not issue_id:
                    continue
                severity = str(issue.get("severity") or "warning")
                self._open_issues[issue_id] = issue
                last = self._last_alert_at.get(issue_id)
                if last is not None and (now - last) < self.realert_seconds:
                    continue
                if self._send_notification(
                    title=f"MiLumo needs attention: {issue.get('title') or issue_id}",
                    message=self._format_issue_message(issue),
                    priority="high" if severity == "critical" else "default",
                    tags=["warning", "milumo"] if severity != "critical" else ["rotating_light", "milumo"],
                ):
                    self._last_alert_at[issue_id] = now

        return snap

    def _format_issue_message(self, issue: Dict[str, Any]) -> str:
        parts = [
            str(issue.get("detail") or ""),
            str(issue.get("action") or ""),
            f"Open admin: {self.admin_url}",
        ]
        return "\n".join(p for p in parts if p)

    def _send_notification(
        self,
        *,
        title: str,
        message: str,
        priority: str,
        tags: List[str],
    ) -> bool:
        if not self._notification_sender:
            return False
        try:
            return bool(
                self._notification_sender(
                    message,
                    title=title,
                    priority=priority,
                    tags=tags,
                    click_url=self.admin_url,
                )
            )
        except Exception as exc:
            logger.error("Failed to send health notification: %s", exc)
            return False


def build_connection_snapshot(
    *,
    hue_client: Any = None,
    hue_reconnect_status: Optional[Dict[str, Any]] = None,
    tuya_client: Any = None,
    alexa_tts_manager: Any = None,
    alexa_event_gateway: Any = None,
    alexa_device_manager: Any = None,
    notification_manager: Any = None,
    tts_auth_job: Optional[Dict[str, Any]] = None,
    admin_url: str = "http://raspberrypi.local:8081/",
) -> Dict[str, Any]:
    """Assemble a UI-friendly health snapshot from live components."""
    services: Dict[str, Any] = {}
    issues: List[Dict[str, Any]] = []

    # --- Hue ---
    hue: Dict[str, Any] = {
        "id": "hue",
        "name": "Philips Hue Bridge",
        "state": "unknown",
        "ok": False,
        "detail": "",
        "actions": ["Wait for background reconnect", "Check bridge power/network"],
    }
    if hue_client is None:
        hue["state"] = "unavailable"
        hue["detail"] = "No Hue client (bridge offline at startup or not configured)"
        issues.append(
            {
                "id": "hue_unavailable",
                "severity": "warning",
                "title": "Hue bridge unavailable",
                "detail": hue["detail"],
                "action": "Open admin Connections panel. Background reconnect will retry automatically.",
            }
        )
    else:
        try:
            reachable = bool(hue_client.test_connection())
        except Exception as exc:
            reachable = False
            hue["detail"] = f"Probe error: {exc}"
        if reachable:
            try:
                lights = hue_client.get_lights()
                hue["state"] = "ok"
                hue["ok"] = True
                hue["detail"] = f"Connected — {len(lights)} light(s)"
                hue["lights"] = {
                    "count": len(lights),
                    "names": [l.get("name") for l in lights],
                }
            except Exception as exc:
                hue["state"] = "degraded"
                hue["detail"] = f"Reachable but light list failed: {exc}"
                issues.append(
                    {
                        "id": "hue_lights_error",
                        "severity": "warning",
                        "title": "Hue lights list failed",
                        "detail": str(exc),
                        "action": "Bridge answers ping but API is flaky — retry from admin.",
                    }
                )
        else:
            hue["state"] = "down"
            hue["detail"] = hue.get("detail") or "Bridge not responding"
            issues.append(
                {
                    "id": "hue_down",
                    "severity": "warning",
                    "title": "Hue bridge down",
                    "detail": hue["detail"],
                    "action": "Background reconnect is active. Check power/LAN on the Hue bridge.",
                }
            )
    if hue_reconnect_status:
        hue["reconnect"] = hue_reconnect_status
    services["hue"] = hue

    # --- Tuya ---
    tuya: Dict[str, Any] = {
        "id": "tuya",
        "name": "Tuya IoT",
        "state": "unknown",
        "ok": False,
        "detail": "",
        "actions": ["Refresh Tuya inventory from admin"],
    }
    if tuya_client is None:
        tuya["state"] = "disabled"
        tuya["detail"] = "Tuya not configured"
        tuya["ok"] = True  # optional integration
    else:
        try:
            # Prefer a cheap token/auth status if present
            if hasattr(tuya_client, "_is_token_valid") and callable(tuya_client._is_token_valid):
                ok = bool(tuya_client._is_token_valid())
            elif getattr(tuya_client, "access_token", None):
                ok = True
            else:
                # Client constructed; may lazy-auth on first call.
                ok = True
            if ok:
                tuya["state"] = "ok"
                tuya["ok"] = True
                tuya["detail"] = "Connected" if getattr(tuya_client, "access_token", None) else "Configured (lazy auth)"
            else:
                tuya["state"] = "degraded"
                tuya["detail"] = "Client present but token invalid"
                issues.append(
                    {
                        "id": "tuya_auth",
                        "severity": "warning",
                        "title": "Tuya not authenticated",
                        "detail": tuya["detail"],
                        "action": "Use Refresh Tuya Devices on the admin page.",
                    }
                )
        except Exception as exc:
            tuya["state"] = "error"
            tuya["detail"] = str(exc)
            issues.append(
                {
                    "id": "tuya_error",
                    "severity": "warning",
                    "title": "Tuya error",
                    "detail": str(exc),
                    "action": "Check config/tuya_config.json and network.",
                }
            )
    services["tuya"] = tuya

    # --- Alexa TTS ---
    tts: Dict[str, Any] = {
        "id": "alexa_tts",
        "name": "Alexa TTS (cookie)",
        "state": "unknown",
        "ok": False,
        "detail": "",
        "actions": [
            "Open Connections → Renew Alexa TTS cookie",
            "Complete Amazon login in the proxy browser URL",
            "Run Test TTS after login",
        ],
        "auth_job": tts_auth_job or {"state": "idle"},
    }
    if alexa_tts_manager is None:
        tts["state"] = "disabled"
        tts["detail"] = "TTS manager not loaded"
    else:
        status = alexa_tts_manager.get_status()
        tts["status"] = status
        cookie_present = bool(status.get("cookie_present"))
        age_days = status.get("cookie_age_days")
        last_error = status.get("last_error")
        session_ok = status.get("session_ok")

        if not status.get("configured"):
            tts["state"] = "disabled"
            tts["detail"] = "TTS disabled in config/alexa_tts.json"
            tts["ok"] = True
        elif not status.get("node_installed"):
            tts["state"] = "error"
            tts["detail"] = "Node.js not found (check ~/.local/bin/node and systemd PATH)"
            issues.append(
                {
                    "id": "tts_node",
                    "severity": "critical",
                    "title": "Alexa TTS: Node.js missing",
                    "detail": tts["detail"],
                    "action": (
                        "Install Node under ~/.local/bin, set MILUMO_NODE_PATH, "
                        "and ensure the systemd unit Environment=PATH includes ~/.local/bin"
                    ),
                }
            )
        elif not cookie_present:
            tts["state"] = "needs_renewal"
            tts["detail"] = "No Amazon cookie — login required"
            issues.append(
                {
                    "id": "tts_cookie_missing",
                    "severity": "critical",
                    "title": "Alexa TTS cookie missing",
                    "detail": tts["detail"],
                    "action": f"Renew from admin: {admin_url}",
                }
            )
        elif session_ok is False or (last_error and "auth" in str(last_error).lower()):
            tts["state"] = "needs_renewal"
            tts["detail"] = f"Session invalid: {last_error or 'auth failed'}"
            issues.append(
                {
                    "id": "tts_session_invalid",
                    "severity": "critical",
                    "title": "Alexa TTS needs re-login",
                    "detail": tts["detail"],
                    "action": f"Renew cookie from admin: {admin_url}",
                }
            )
        elif isinstance(age_days, (int, float)) and age_days >= ConnectionHealthService.TTS_COOKIE_CRITICAL_DAYS:
            tts["state"] = "needs_renewal"
            tts["detail"] = f"Cookie is {age_days:.0f} days old — renew soon"
            issues.append(
                {
                    "id": "tts_cookie_old",
                    "severity": "critical",
                    "title": "Alexa TTS cookie very old",
                    "detail": tts["detail"],
                    "action": f"Renew cookie from admin: {admin_url}",
                }
            )
        elif isinstance(age_days, (int, float)) and age_days >= ConnectionHealthService.TTS_COOKIE_WARN_DAYS:
            tts["state"] = "warning"
            tts["ok"] = True
            tts["detail"] = f"Cookie is {age_days:.0f} days old — renew recommended"
            issues.append(
                {
                    "id": "tts_cookie_aging",
                    "severity": "warning",
                    "title": "Alexa TTS cookie aging",
                    "detail": tts["detail"],
                    "action": f"Renew cookie from admin before it expires: {admin_url}",
                }
            )
        elif status.get("available"):
            tts["state"] = "ok"
            tts["ok"] = True
            age_txt = f", cookie age {age_days:.1f}d" if isinstance(age_days, (int, float)) else ""
            tts["detail"] = f"Ready (device: {status.get('default_device') or 'default'}{age_txt})"
        else:
            tts["state"] = "degraded"
            tts["detail"] = "Configured but not available"
            issues.append(
                {
                    "id": "tts_unavailable",
                    "severity": "warning",
                    "title": "Alexa TTS unavailable",
                    "detail": tts["detail"],
                    "action": "Check config and renew cookie from admin.",
                }
            )
    services["alexa_tts"] = tts

    # --- Alexa event gateway ---
    eg: Dict[str, Any] = {
        "id": "alexa_event_gateway",
        "name": "Alexa Event Gateway",
        "state": "unknown",
        "ok": False,
        "detail": "",
        "actions": ["Re-link skill / AcceptGrant if refresh fails"],
    }
    if alexa_event_gateway is None:
        eg["state"] = "disabled"
        eg["ok"] = True
        eg["detail"] = "Not configured"
    else:
        try:
            payload = alexa_event_gateway.health_payload(
                trigger_device_count=0
            )
            eg["status"] = payload
            expires = payload.get("access_token_expires_at")
            token_available = bool(payload.get("token_available"))
            if not payload.get("enabled"):
                eg["state"] = "disabled"
                eg["ok"] = True
                eg["detail"] = "Event gateway disabled (no client credentials)"
            elif not token_available:
                eg["state"] = "needs_renewal"
                eg["detail"] = "No AcceptGrant tokens stored"
                issues.append(
                    {
                        "id": "event_gateway_tokens",
                        "severity": "warning",
                        "title": "Alexa event gateway tokens missing",
                        "detail": eg["detail"],
                        "action": "Disable/enable the skill to trigger AcceptGrant again.",
                    }
                )
            else:
                # Expired access token is OK if refresh_token exists — refresh is on-demand.
                eg["state"] = "ok"
                eg["ok"] = True
                eg["detail"] = f"Tokens available (access expires {expires or 'unknown'})"
        except Exception as exc:
            eg["state"] = "error"
            eg["detail"] = str(exc)
    services["alexa_event_gateway"] = eg

    # --- Notifications ---
    ntfy: Dict[str, Any] = {
        "id": "notifications",
        "name": "ntfy notifications",
        "state": "unknown",
        "ok": False,
        "detail": "",
        "actions": ["Configure config/notifications.json"],
    }
    if notification_manager is None:
        ntfy["state"] = "disabled"
        ntfy["detail"] = "Notification manager not loaded"
    elif not notification_manager.is_enabled():
        ntfy["state"] = "disabled"
        ntfy["ok"] = True
        ntfy["detail"] = "Disabled — enable to receive renewal alerts"
    else:
        ntfy["state"] = "ok"
        ntfy["ok"] = True
        cfg = getattr(notification_manager, "config", {}) or {}
        ntfy["detail"] = f"Enabled → {cfg.get('server_url')}/{cfg.get('topic')}"
    recent_notifications: List[Dict[str, Any]] = []
    if notification_manager is not None and hasattr(notification_manager, "recent"):
        try:
            recent_notifications = list(notification_manager.recent(limit=30) or [])
        except Exception as exc:
            logger.warning("Failed to load recent notifications: %s", exc)
            recent_notifications = []
    ntfy["recent"] = recent_notifications
    if recent_notifications:
        latest = recent_notifications[0]
        latest_title = latest.get("title") or latest.get("message") or "(no title)"
        latest_when = latest.get("timestamp") or ""
        ntfy["detail"] = (
            f"{ntfy.get('detail') or 'Notifications'} · last: {latest_title}"
            + (f" @ {latest_when}" if latest_when else "")
        )
    services["notifications"] = ntfy

    # --- Devices / HomeKit bridge ---
    devices: Dict[str, Any] = {
        "id": "milumo_devices",
        "name": "MiLumo devices",
        "state": "ok" if alexa_device_manager else "disabled",
        "ok": bool(alexa_device_manager),
        "detail": "",
    }
    if alexa_device_manager:
        try:
            count = len(alexa_device_manager.get_devices())
            devices["detail"] = f"{count} device(s) loaded"
            devices["count"] = count
        except Exception as exc:
            devices["state"] = "error"
            devices["ok"] = False
            devices["detail"] = str(exc)
    services["milumo_devices"] = devices

    critical = sum(1 for i in issues if i.get("severity") == "critical")
    warnings = sum(1 for i in issues if i.get("severity") == "warning")
    if critical:
        overall = "critical"
    elif warnings:
        overall = "warning"
    else:
        overall = "ok"

    return {
        "success": True,
        "overall": overall,
        "summary": {
            "critical": critical,
            "warnings": warnings,
            "ok_services": sum(1 for s in services.values() if s.get("ok")),
            "total_services": len(services),
        },
        "services": services,
        "issues": issues,
        "admin_url": admin_url,
        "renewal_guide": {
            "alexa_tts": [
                "1. Open this admin page on a phone or laptop on the home Wi‑Fi.",
                "2. Click “Start Alexa TTS renewal”.",
                "3. Open the shown proxy URL and sign in to Amazon (incl. 2FA).",
                "4. Wait until status shows success, then click “Test TTS”.",
                "5. If device name is wrong, list Echo devices and update default device.",
            ],
            "hue": [
                "Hue reconnects automatically in the background.",
                "If it stays down, power-cycle the Hue bridge and wait 1–2 minutes.",
                "Siri/Alexa non-Hue devices keep working while Hue is down.",
            ],
            "event_gateway": [
                "Used for alexa_trigger outbound events, not normal skill TurnOn.",
                "If broken, disable and re-enable the skill to re-run AcceptGrant.",
            ],
        },
    }
