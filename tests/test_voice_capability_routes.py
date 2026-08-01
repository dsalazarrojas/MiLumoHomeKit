import os
import unittest
from unittest.mock import patch

from alexa_device_manager import AlexaDevice
from rest_api_server import RestAPIServer


class _AuditLog:
    def record(self, *_args, **_kwargs):
        return None


class _VoiceManager:
    def __init__(self):
        self.device = AlexaDevice(
            "MacDaniel",
            "tv",
            {"on": {"type": "url", "url": "http://mac/on"}},
            channels={
                "1": {
                    "name": "WhatsApp",
                    "url": "http://mac/private",
                    "headers": {"Authorization": "Bearer must-not-leak"},
                }
            },
        )

    def get_devices(self):
        return [self.device]

    def get_device(self, name):
        return self.device if name == self.device.name else None

    def register_trigger_command_handler(self, _handler):
        return None

    def execute_channel(self, device, candidates):
        if device == "MacDaniel" and candidates == ["WhatsApp"]:
            return "1", self.device.channels["1"]
        return None

    def toggle_device(self, device):
        return device == "MacDaniel"

    def get_device_state(self, device):
        return True if device == "MacDaniel" else None


class VoiceCapabilityRouteTests(unittest.TestCase):
    def setUp(self):
        self.tokens = patch.dict(os.environ, {
            "MILUMO_ADMIN_TOKEN": "admin-secret",
            "MILUMO_MANAGEMENT_TOKEN": "",
            "MILUMO_OPERATOR_TOKEN": "",
            "MILUMO_AUTOMATION_TOKEN": "",
            "MILUMO_VOICE_TOKEN": "voice-secret",
        }, clear=False)
        self.tokens.start()
        self.addCleanup(self.tokens.stop)
        server = RestAPIServer(
            alexa_device_manager=_VoiceManager(),
            host="127.0.0.1",
            port=0,
            audit_log=_AuditLog(),
        )
        self.client = server.app.test_client()
        self.headers = {"Authorization": "Bearer voice-secret"}

    def test_voice_role_can_select_channel_without_secret_leak(self):
        response = self.client.post(
            "/alexa-devices/MacDaniel/channel",
            headers=self.headers,
            json={"channel": "WhatsApp"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["name"], "WhatsApp")
        self.assertNotIn("must-not-leak", response.get_data(as_text=True))
        self.assertNotIn("private", response.get_data(as_text=True))

    def test_voice_role_can_toggle_and_read_state(self):
        toggle = self.client.post("/alexa-devices/MacDaniel/toggle", headers=self.headers)
        state = self.client.get("/alexa-devices/MacDaniel/state", headers=self.headers)
        self.assertEqual(toggle.status_code, 200)
        self.assertEqual(state.status_code, 200)
        self.assertTrue(state.get_json()["is_on"])

    def test_routes_still_require_authentication(self):
        self.assertEqual(self.client.get("/alexa-devices/MacDaniel/state").status_code, 401)
        self.assertEqual(
            self.client.post("/alexa-devices/MacDaniel/channel", json={"channel": "WhatsApp"}).status_code,
            401,
        )


if __name__ == "__main__":
    unittest.main()
