import os
import unittest
from unittest.mock import patch

from rest_api_server import RestAPIServer


class ManagementAuthTests(unittest.TestCase):
    def test_management_routes_require_token_but_health_does_not(self):
        with patch.dict(os.environ, {"MILUMO_MANAGEMENT_TOKEN": "secret"}, clear=False):
            server = RestAPIServer(port=0, host="127.0.0.1")
            client = server.app.test_client()
            self.assertEqual(client.get("/health").status_code, 200)
            self.assertEqual(client.get("/status").status_code, 401)
            self.assertEqual(client.get("/status", headers={"Authorization": "Bearer secret"}).status_code, 200)

    def test_operator_can_read_but_not_admin_routes(self):
        with patch.dict(os.environ, {
            "MILUMO_ADMIN_TOKEN": "admin-secret",
            "MILUMO_OPERATOR_TOKEN": "operator-secret",
            "MILUMO_OPERATOR_PERMISSIONS": "read,control",
        }, clear=False):
            server = RestAPIServer(port=0, host="127.0.0.1")
            client = server.app.test_client()
            operator = {"Authorization": "Bearer operator-secret"}
            self.assertEqual(client.get("/status", headers=operator).status_code, 200)
            self.assertEqual(client.get("/diagnostics", headers=operator).status_code, 200)
            self.assertEqual(client.post("/restart-bridge", headers=operator).status_code, 403)

    def test_notify_is_not_public(self):
        with patch.dict(os.environ, {"MILUMO_MANAGEMENT_TOKEN": "secret"}, clear=False):
            server = RestAPIServer(port=0, host="127.0.0.1")
            client = server.app.test_client()
            self.assertNotEqual(client.post("/notify").status_code, 200)

    def test_automation_token_is_limited_to_event_endpoints(self):
        with patch.dict(os.environ, {
            "MILUMO_ADMIN_TOKEN": "admin-secret",
            "MILUMO_AUTOMATION_TOKEN": "automation-secret",
        }, clear=False):
            server = RestAPIServer(port=0, host="127.0.0.1")
            client = server.app.test_client()
            automation = {"Authorization": "Bearer automation-secret"}
            self.assertEqual(client.get("/status", headers=automation).status_code, 403)
            self.assertNotEqual(client.post("/notify", headers=automation).status_code, 401)
            self.assertNotEqual(client.post("/alexa/say", headers=automation).status_code, 401)

    def test_voice_token_is_limited_to_device_control(self):
        with patch.dict(os.environ, {
            "MILUMO_ADMIN_TOKEN": "admin-secret",
            "MILUMO_VOICE_TOKEN": "voice-secret",
        }, clear=False):
            server = RestAPIServer(port=0, host="127.0.0.1")
            client = server.app.test_client()
            voice = {"Authorization": "Bearer voice-secret"}
            self.assertEqual(client.get("/status", headers=voice).status_code, 200)
            # The test server has no device manager; 503 proves auth passed
            # and the request reached the route rather than being rejected.
            self.assertEqual(client.get("/alexa-devices", headers=voice).status_code, 503)
            self.assertEqual(client.get("/hue-lights", headers=voice).status_code, 503)
            self.assertEqual(client.post("/restart-bridge", headers=voice).status_code, 403)
            self.assertEqual(client.post("/notify", headers=voice).status_code, 403)
