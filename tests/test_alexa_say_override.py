import os
import threading
import unittest
from unittest.mock import patch

from alexa_device_manager import AlexaDevice, AlexaDeviceManager
from rest_api_server import RestAPIServer


class _AuditLog:
    def record(self, *args, **kwargs):
        return None


class _RouteManager:
    def __init__(self):
        self.called_with = None

    def get_devices(self):
        return []

    def register_trigger_command_handler(self, _handler):
        return None

    def execute_alexa_command(self, device, command, message=None):
        self.called_with = (device, command, message)
        return True


class AlexaSayOverrideTests(unittest.TestCase):
    def test_device_manager_uses_override_without_mutating_configuration(self):
        manager = object.__new__(AlexaDeviceManager)
        configured = {
            "type": "alexa_say",
            "message": "mensaje configurado",
            "device": "Echo pop de Daniel",
        }
        manager.devices = {
            "Llego Paquete": AlexaDevice(
                "Llego Paquete",
                "switch",
                {"on": configured},
            )
        }
        manager._lock = threading.RLock()
        manager.device_states = {}
        received = []
        manager.say_command_handler = lambda device, command, config: received.append(config) or True

        result = manager.execute_alexa_command(
            "Llego Paquete",
            "on",
            message="hola cómo estás",
        )

        self.assertTrue(result)
        self.assertEqual(received[0]["message"], "hola cómo estás")
        self.assertEqual(configured["message"], "mensaje configurado")

    def test_rest_route_forwards_message_override(self):
        manager = _RouteManager()
        empty_tokens = {
            "MILUMO_ADMIN_TOKEN": "",
            "MILUMO_MANAGEMENT_TOKEN": "",
            "MILUMO_OPERATOR_TOKEN": "",
            "MILUMO_AUTOMATION_TOKEN": "",
            "MILUMO_VOICE_TOKEN": "",
        }
        with patch.dict(os.environ, empty_tokens, clear=False):
            server = RestAPIServer(
                alexa_device_manager=manager,
                host="127.0.0.1",
                port=0,
                audit_log=_AuditLog(),
            )
            response = server.app.test_client().post(
                "/alexa-devices/Llego%20Paquete/command",
                json={"command": "on", "message": "hola cómo estás"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            manager.called_with,
            ("Llego Paquete", "on", "hola cómo estás"),
        )


if __name__ == "__main__":
    unittest.main()
