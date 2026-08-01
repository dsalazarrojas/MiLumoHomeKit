"""Hue startup must not take down combined mode (Alexa/API/HomeKit)."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from hue_client import HueClient, HueDiscoveryError


class TestHueRequiredOnlyInHueMode:
    def test_hue_required_only_for_hue_mode(self):
        # Import inside test so optional pyhap deps stay isolated if missing.
        from main import MiLumoHomeKitBridge

        hue_only = MiLumoHomeKitBridge.__new__(MiLumoHomeKitBridge)
        hue_only.test_mode = "hue"
        combined = MiLumoHomeKitBridge.__new__(MiLumoHomeKitBridge)
        combined.test_mode = "combined"
        alexa = MiLumoHomeKitBridge.__new__(MiLumoHomeKitBridge)
        alexa.test_mode = "alexa"

        assert hue_only._hue_is_required() is True
        assert combined._hue_is_required() is False
        assert alexa._hue_is_required() is False

    def test_initialize_hue_client_preserves_existing_on_failure(self):
        from main import MiLumoHomeKitBridge

        bridge = MiLumoHomeKitBridge.__new__(MiLumoHomeKitBridge)
        bridge.test_mode = "combined"
        bridge.bridge_ip = None
        existing = object()
        bridge.hue_client = existing

        with patch("main.HueClient", side_effect=HueDiscoveryError("bridge down")):
            ok = bridge.initialize_hue_client()

        assert ok is False
        # Reconnect rebuild failures must not wipe a best-effort client.
        assert bridge.hue_client is existing

    def test_initialize_hue_client_stays_none_when_first_init_fails(self):
        from main import MiLumoHomeKitBridge

        bridge = MiLumoHomeKitBridge.__new__(MiLumoHomeKitBridge)
        bridge.test_mode = "combined"
        bridge.bridge_ip = None
        bridge.hue_client = None

        with patch("main.HueClient", side_effect=HueDiscoveryError("bridge down")):
            ok = bridge.initialize_hue_client()

        assert ok is False
        assert bridge.hue_client is None

    def test_combined_run_continues_when_hue_init_fails(self):
        from main import MiLumoHomeKitBridge

        bridge = MiLumoHomeKitBridge.__new__(MiLumoHomeKitBridge)
        bridge.test_mode = "combined"
        bridge.hue_client = None
        bridge.alexa_device_manager = None
        bridge.rest_api_server = None
        bridge.driver = MagicMock()
        bridge.combined_bridge = None
        bridge.notification_manager = None
        bridge.alexa_tts_manager = None
        bridge._shutdown_requested = True  # exit main loop immediately
        bridge.api_port = 8081
        bridge.homekit_port = 51826

        bridge.initialize_config_manager = MagicMock(return_value=True)
        bridge.initialize_tuya_client = MagicMock(return_value=True)
        bridge.initialize_hue_client = MagicMock(return_value=False)
        bridge.initialize_alexa_device_manager = MagicMock(return_value=True)
        bridge.initialize_homekit_driver = MagicMock(return_value=True)
        bridge.create_combined_bridge = MagicMock(return_value=True)
        bridge.initialize_notification_manager = MagicMock(return_value=True)
        bridge.initialize_alexa_tts_manager = MagicMock(return_value=True)
        bridge.initialize_rest_api_server = MagicMock(return_value=True)
        bridge.display_startup_info = MagicMock()
        bridge.shutdown = MagicMock()

        code = bridge.run()

        assert code == 0
        bridge.initialize_alexa_device_manager.assert_called_once()
        bridge.initialize_rest_api_server.assert_called_once()
        bridge.create_combined_bridge.assert_called_once()
        bridge.driver.start.assert_called_once()

    def test_hue_only_run_still_aborts_when_hue_init_fails(self):
        from main import MiLumoHomeKitBridge

        bridge = MiLumoHomeKitBridge.__new__(MiLumoHomeKitBridge)
        bridge.test_mode = "hue"
        bridge.hue_client = None
        bridge._shutdown_requested = False

        bridge.initialize_config_manager = MagicMock(return_value=True)
        bridge.initialize_tuya_client = MagicMock(return_value=True)
        bridge.initialize_hue_client = MagicMock(return_value=False)
        bridge.initialize_alexa_device_manager = MagicMock()
        bridge.shutdown = MagicMock()

        code = bridge.run()

        assert code == 1
        bridge.initialize_alexa_device_manager.assert_not_called()


class TestHueClientBestEffort:
    def test_saved_config_kept_when_probe_and_rediscovery_fail(self, tmp_path: Path, caplog):
        config_path = tmp_path / "hue_config.json"
        config_path.write_text(
            json.dumps({"bridge_ip": "192.168.88.173", "username": "test-user"}),
            encoding="utf-8",
        )

        with patch.object(HueClient, "test_connection", return_value=False), patch.object(
            HueClient, "discover_bridge", side_effect=HueDiscoveryError("no bridges")
        ), caplog.at_level(logging.WARNING):
            client = HueClient(config_file=str(config_path))

        assert client.bridge_ip == "192.168.88.173"
        assert client.username == "test-user"
        assert client.base_url == "http://192.168.88.173/api/test-user"
        assert "best-effort" in caplog.text.lower() or "falling back" in caplog.text.lower()


class TestAlexaDiscoveryHueIsolation:
    def test_preview_endpoints_survives_hue_get_lights_failure(self):
        from alexa_smarthome import AlexaSmartHomeBridge

        hue = MagicMock()
        hue.get_lights.side_effect = Exception("Hue timeout")

        device = MagicMock()
        device.name = "Baño"
        device.type = "group"
        device.alexa_exclude = False

        handler = AlexaSmartHomeBridge(
            hue_client=hue,
            alexa_devices=[device],
            event_gateway_client=None,
        )

        endpoints = handler.preview_endpoints()
        names = [e.get("friendlyName") for e in endpoints]
        assert "Baño" in names
        # Hue endpoints omitted, but non-Hue still present
        assert all(not str(e.get("endpointId", "")).startswith("hue-light:") for e in endpoints)
