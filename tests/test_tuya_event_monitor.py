import json
from pathlib import Path
from unittest.mock import MagicMock

from tuya_event_monitor import TuyaEventMonitor


def _config(path: Path) -> None:
    path.write_text(json.dumps({
        "poll_interval_seconds": 1,
        "automations": [{
            "name": "doorbell",
            "device_id": "sensor-1",
            "datapoint": "shock_state",
            "value": "vibration",
            "cooldown_seconds": 15,
            "ntfy": {"message": "Tocaron el interfon"},
            "alexa": {"text": "Tocaron el interfon", "device": "Echo"},
        }],
    }))


def test_tuya_event_triggers_on_transition(tmp_path):
    config = tmp_path / "automations.json"
    _config(config)
    client = MagicMock()
    client.get_device_info.side_effect = [
        {"status": [{"code": "shock_state", "value": "none"}]},
        {"status": [{"code": "shock_state", "value": "vibration"}]},
    ]
    notifications = MagicMock()
    tts = MagicMock()
    monitor = TuyaEventMonitor(
        tuya_client=client,
        config_path=config,
        notification_manager=notifications,
        alexa_tts_manager=tts,
    )

    monitor._poll_once()
    monitor._poll_once()
    monitor._actions.shutdown(wait=True)

    notifications.send.assert_called_once_with(
        message="Tocaron el interfon",
        title=None,
        priority=None,
        tags=None,
        click_url=None,
        attach_url=None,
        topic=None,
        server_url=None,
        source="tuya_automation:doorbell",
    )
    tts.speak.assert_called_once_with(text="Tocaron el interfon", device="Echo", language=None)


def test_existing_event_does_not_trigger_on_startup(tmp_path):
    config = tmp_path / "automations.json"
    _config(config)
    client = MagicMock()
    client.get_device_info.return_value = {
        "status": [{"code": "shock_state", "value": "vibration"}]
    }
    notifications = MagicMock()
    monitor = TuyaEventMonitor(
        tuya_client=client,
        config_path=config,
        notification_manager=notifications,
    )

    monitor._poll_once()
    monitor._actions.shutdown(wait=True)

    notifications.send.assert_not_called()


def test_disabled_rules_are_not_loaded(tmp_path):
    config = tmp_path / "automations.json"
    config.write_text(json.dumps({"automations": [{"enabled": False}]}))
    monitor = TuyaEventMonitor(tuya_client=MagicMock(), config_path=config)
    assert monitor.automations == []


def test_pushed_report_triggers_on_first_vibration_report(tmp_path):
    config = tmp_path / "automations.json"
    _config(config)
    notifications = MagicMock()
    monitor = TuyaEventMonitor(
        tuya_client=MagicMock(),
        config_path=config,
        notification_manager=notifications,
    )

    assert monitor.handle_status_report(
        "sensor-1", [{"code": "shock_state", "value": "vibration"}]
    ) == 1
    monitor._actions.shutdown(wait=True)
    notifications.send.assert_called_once()
