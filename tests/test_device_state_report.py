"""Device power-state reporting for Alexa ReportState."""

from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from alexa_device_manager import AlexaDevice, AlexaDeviceManager
from alexa_smarthome import AlexaSmartHomeBridge


class DeviceStateReportTests(unittest.TestCase):
    def _manager_with(self, device: AlexaDevice) -> AlexaDeviceManager:
        manager = AlexaDeviceManager.__new__(AlexaDeviceManager)
        manager.devices = {device.name: device}
        manager.device_states = {}
        manager.channel_states = {}
        manager._lock = __import__("threading").RLock()
        manager.http_timeout = 10
        manager.http_session = MagicMock()
        return manager

    def test_unknown_url_device_defaults_to_off_not_none(self):
        device = AlexaDevice(
            "MacDaniel",
            "tv",
            {
                "on": {"type": "url", "url": "http://studio.local:8082/on"},
                "off": {"type": "url", "url": "http://studio.local:8082/off"},
            },
        )
        manager = self._manager_with(device)
        # Force probe failure path without network.
        manager._status_probe_url = lambda _commands: None  # type: ignore[method-assign]
        self.assertIs(manager.get_device_state("MacDaniel"), False)

    def test_url_status_probe_reports_on_when_host_answers(self):
        device = AlexaDevice(
            "MacDaniel",
            "tv",
            {
                "on": {"type": "url", "url": "http://studio.local:8082/on"},
                "off": {"type": "url", "url": "http://studio.local:8082/off"},
            },
        )
        manager = self._manager_with(device)
        response = MagicMock()
        response.status_code = 200
        manager.http_session.get.return_value = response

        self.assertTrue(manager.get_device_state("MacDaniel"))
        manager.http_session.get.assert_called()
        called_url = manager.http_session.get.call_args[0][0]
        self.assertEqual(called_url, "http://studio.local:8082/status")

    def test_report_state_returns_off_instead_of_unreachable_for_known_device(self):
        device = AlexaDevice(
            "MacDaniel",
            "tv",
            {
                "on": {"type": "url", "url": "http://studio.local:8082/on"},
                "off": {"type": "url", "url": "http://studio.local:8082/off"},
            },
        )
        manager = self._manager_with(device)
        manager._status_probe_url = lambda _commands: None  # type: ignore[method-assign]
        bridge = AlexaSmartHomeBridge(None, alexa_device_provider=manager.get_devices)
        endpoint_id = bridge.preview_endpoints()[0]["endpointId"]
        directive = {
            "directive": {
                "header": {
                    "namespace": "Alexa",
                    "name": "ReportState",
                    "payloadVersion": "3",
                    "messageId": "m1",
                },
                "endpoint": {"endpointId": endpoint_id},
            }
        }
        # manager.get_devices is a bound method; _device_manager uses __self__
        response, status = bridge.handle_directive(directive)
        self.assertEqual(status, 200)
        self.assertEqual(response["event"]["header"]["name"], "StateReport")
        power = next(
            p for p in response["context"]["properties"] if p["name"] == "powerState"
        )
        self.assertEqual(power["value"], "OFF")

    def test_status_probe_url_never_uses_power_endpoints(self):
        manager = self._manager_with(
            AlexaDevice("x", "tv", {"on": {"type": "url", "url": "http://h/on"}})
        )
        self.assertEqual(
            manager._status_probe_url({"on": {"type": "url", "url": "http://h/on"}}),
            "http://h/status",
        )
        self.assertIsNone(
            manager._status_probe_url({"on": {"type": "url", "url": "http://h/power"}})
        )

    def test_tuya_switch_uses_live_state(self):
        device = AlexaDevice(
            "Cocina",
            "switch",
            {},
            tuya_device_id="tuya-id",
            tuya_switch_code="switch_3",
        )
        manager = self._manager_with(device)
        manager.tuya_client = MagicMock()
        manager.tuya_client.get_device_state.return_value = True

        self.assertTrue(manager.get_device_state("Cocina"))
        manager.tuya_client.get_device_state.assert_called_once_with("tuya-id", "switch_3")

    def test_shared_ir_power_key_is_toggle_only(self):
        device = AlexaDevice(
            "Samsung",
            "tv",
            {},
            tuya_device_id="hub-id",
            tuya_ir_remote_id="remote-id",
            tuya_ir_category_id=2,
            tuya_ir_key_on="Power",
            tuya_ir_key_off="power",
        )
        manager = self._manager_with(device)
        manager._execute_device_command = MagicMock(return_value=True)
        manager.device_states["Samsung"] = False

        self.assertTrue(device.is_toggle_only())
        self.assertTrue(manager.toggle_device("Samsung"))
        manager._execute_device_command.assert_called_once_with("Samsung", "on", visited=set())
        self.assertNotIn("Samsung", manager.device_states)


if __name__ == "__main__":
    unittest.main()
