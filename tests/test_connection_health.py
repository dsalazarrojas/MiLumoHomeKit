"""Connection health snapshot and watchdog alert de-dupe."""

from __future__ import annotations

import time
from unittest.mock import MagicMock

from connection_health import ConnectionHealthService, build_connection_snapshot


def test_snapshot_flags_missing_tts_cookie():
    tts = MagicMock()
    tts.get_status.return_value = {
        "available": False,
        "configured": True,
        "node_installed": True,
        "cookie_present": False,
        "needs_renewal": True,
        "default_device": "Echo",
    }
    snap = build_connection_snapshot(alexa_tts_manager=tts, admin_url="http://pi/")
    assert snap["overall"] in {"critical", "warning"}
    assert any(i["id"] == "tts_cookie_missing" for i in snap["issues"])
    assert snap["services"]["alexa_tts"]["state"] == "needs_renewal"


def test_snapshot_hue_down_issue():
    hue = MagicMock()
    hue.test_connection.return_value = False
    snap = build_connection_snapshot(hue_client=hue)
    assert snap["services"]["hue"]["state"] == "down"
    assert any(i["id"] == "hue_down" for i in snap["issues"])


def test_watchdog_alerts_once_until_realert():
    sent = []

    def sender(message, title=None, priority=None, tags=None, click_url=None):
        sent.append(title)
        return True

    issue = {
        "id": "tts_cookie_missing",
        "severity": "critical",
        "title": "TTS cookie missing",
        "detail": "need renew",
        "action": "open admin",
    }
    snapshots = [
        {
            "success": True,
            "overall": "critical",
            "services": {},
            "issues": [issue],
        }
    ]

    svc = ConnectionHealthService(
        snapshot_provider=lambda: snapshots[0],
        notification_sender=sender,
        enabled=True,
        realert_seconds=3600,
        interval_seconds=9999,
        initial_delay_seconds=9999,
    )
    svc.check_and_notify()
    svc.check_and_notify()
    assert len(sent) == 1

    # recover then fail again → new alert
    snapshots[0] = {"success": True, "overall": "ok", "services": {}, "issues": []}
    svc.check_and_notify()
    assert any("recovered" in (t or "").lower() for t in sent)

    snapshots[0] = {
        "success": True,
        "overall": "critical",
        "services": {},
        "issues": [issue],
    }
    svc.check_and_notify()
    assert sum(1 for t in sent if t and "needs attention" in t.lower()) >= 2
