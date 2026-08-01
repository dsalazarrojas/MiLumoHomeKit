"""Background Hue reconnect recovery."""

from __future__ import annotations

import threading
import time
from unittest.mock import MagicMock, patch

from hue_reconnect_manager import HueReconnectManager


class TestHueReconnectManager:
    def test_tick_calls_reconcile_and_records_status(self):
        calls = []

        def reconcile():
            calls.append(1)
            return {"status": "ok", "recovered": False, "added": []}

        mgr = HueReconnectManager(
            reconcile,
            interval_seconds=0.05,
            initial_delay_seconds=0.01,
            enabled=True,
        )
        mgr.start()
        time.sleep(0.2)
        mgr.stop()

        assert len(calls) >= 1
        status = mgr.get_status()
        assert status["running"] is False
        assert status["ticks"] >= 1
        assert status["last_result"]["status"] == "ok"

    def test_disabled_does_not_start_thread(self):
        mgr = HueReconnectManager(lambda: {"status": "ok"}, enabled=False)
        mgr.start()
        assert mgr.running is False
        assert mgr.get_status()["enabled"] is False


class TestReconcileHueConnection:
    def test_recovers_missing_client_and_wires(self):
        from main import MiLumoHomeKitBridge

        bridge = MiLumoHomeKitBridge.__new__(MiLumoHomeKitBridge)
        bridge.test_mode = "combined"
        bridge.hue_client = None
        bridge.rest_api_server = MagicMock()
        bridge.combined_bridge = MagicMock()
        bridge.combined_bridge.get_hue_accessories.return_value = []
        bridge.driver = MagicMock()
        bridge.poll_interval = 10
        bridge._shutdown_requested = False
        bridge._hue_reconcile_lock = threading.Lock()
        bridge.bridge_ip = None

        fake_client = MagicMock()
        fake_client.test_connection.return_value = True

        with patch.object(bridge, "initialize_hue_client", side_effect=lambda: setattr(bridge, "hue_client", fake_client) or True), patch.object(
            bridge, "discover_hue_lights", return_value=[{"id": "1", "name": "Daniel"}]
        ), patch("main.HueLightbulb") as HueLightbulb:
            HueLightbulb.return_value = MagicMock(display_name="Daniel", hue_light_id="1")
            result = bridge.reconcile_hue_connection()

        assert result["status"] in {"client_recovered", "accessories_added"}
        assert result["recovered"] is True
        bridge.rest_api_server.set_hue_client.assert_called_with(fake_client)
        bridge.combined_bridge.add_hue_accessory.assert_called_once()

    def test_adds_missing_accessories_when_client_already_ok(self):
        from main import MiLumoHomeKitBridge

        bridge = MiLumoHomeKitBridge.__new__(MiLumoHomeKitBridge)
        bridge.test_mode = "combined"
        bridge.hue_client = MagicMock()
        bridge.hue_client.test_connection.return_value = True
        bridge.rest_api_server = MagicMock()
        bridge.combined_bridge = MagicMock()
        existing = MagicMock(hue_light_id="1", display_name="Daniel")
        bridge.combined_bridge.get_hue_accessories.return_value = [existing]
        bridge.driver = MagicMock()
        bridge.poll_interval = 10
        bridge._shutdown_requested = False
        bridge._hue_reconcile_lock = threading.Lock()

        with patch.object(
            bridge,
            "discover_hue_lights",
            return_value=[
                {"id": "1", "name": "Daniel"},
                {"id": "2", "name": "Hugo"},
            ],
        ), patch("main.HueLightbulb") as HueLightbulb:
            HueLightbulb.return_value = MagicMock(display_name="Hugo", hue_light_id="2")
            result = bridge.reconcile_hue_connection()

        assert result["status"] == "accessories_added"
        assert result["added"] == ["Hugo"]
        bridge.combined_bridge.add_hue_accessory.assert_called_once()

    def test_unreachable_without_rebuild_does_not_raise(self):
        from main import MiLumoHomeKitBridge

        bridge = MiLumoHomeKitBridge.__new__(MiLumoHomeKitBridge)
        bridge.test_mode = "combined"
        previous = MagicMock()
        previous.test_connection.return_value = False
        bridge.hue_client = previous
        bridge.rest_api_server = MagicMock()
        bridge.combined_bridge = MagicMock()
        bridge.driver = MagicMock()
        bridge._shutdown_requested = False
        bridge._hue_reconcile_lock = threading.Lock()
        bridge.bridge_ip = None

        with patch.object(bridge, "initialize_hue_client", return_value=False):
            result = bridge.reconcile_hue_connection()

        assert result["status"] == "unreachable"
        assert result["recovered"] is False
        assert bridge.hue_client is previous


class TestRestApiSetHueClient:
    def test_set_hue_client_updates_smarthome_and_handler(self):
        from rest_api_server import RestAPIServer

        server = RestAPIServer.__new__(RestAPIServer)
        server.hue_client = None
        server.alexa_smarthome_bridge = MagicMock()
        server.alexa_device_manager = MagicMock()
        server._execute_hue_group_member = MagicMock()

        client = MagicMock()
        server.set_hue_client(client)

        assert server.hue_client is client
        assert server.alexa_smarthome_bridge.hue_client is client
        server.alexa_device_manager.register_group_member_handler.assert_called_once()
