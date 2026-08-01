import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

from notification_manager import NotificationManager


class TestNotificationManager(unittest.TestCase):
    def setUp(self):
        self.tmpdir = Path(tempfile.mkdtemp())
        self.config_path = self.tmpdir / "notifications.json"

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _make_manager(self, enabled=True, topic="test-topic"):
        return NotificationManager(config_path=self.config_path)

    def test_creates_default_config_when_missing(self):
        self.assertFalse(self.config_path.exists())
        mgr = NotificationManager(config_path=self.config_path)
        self.assertTrue(self.config_path.exists())
        self.assertFalse(mgr.is_enabled())

    def test_is_enabled_requires_both_enabled_flag_and_topic(self):
        mgr = NotificationManager(config_path=self.config_path)
        self.assertFalse(mgr.is_enabled())

        mgr.update_config({"enabled": True})
        self.assertFalse(mgr.is_enabled())

        mgr.update_config({"topic": "mytopic"})
        self.assertTrue(mgr.is_enabled())

    def test_send_returns_false_when_disabled(self):
        mgr = NotificationManager(config_path=self.config_path)
        result = mgr.send("test message")
        self.assertFalse(result)

    def test_send_successful_request(self):
        mgr = NotificationManager(config_path=self.config_path)
        mgr.update_config({"enabled": True, "topic": "test-topic"})

        with patch("notification_manager.requests.post") as mock_post:
            mock_response = MagicMock()
            mock_response.raise_for_status.return_value = None
            mock_post.return_value = mock_response

            result = mgr.send("Hello", title="Cupón", priority="high", tags=["test"])
            self.assertTrue(result)

            mock_post.assert_called_once()
            # JSON publish goes to server root, not /topic (accents in title need body)
            url = mock_post.call_args[0][0]
            self.assertTrue(url.rstrip("/").endswith("ntfy.sh") or "ntfy" in url)
            headers = mock_post.call_args[1]["headers"]
            self.assertIn("application/json", headers.get("Content-Type", ""))
            payload = json.loads(mock_post.call_args[1]["data"].decode("utf-8"))
            self.assertEqual(payload["topic"], "test-topic")
            self.assertEqual(payload["title"], "Cupón")
            self.assertEqual(payload["priority"], 4)  # high -> 4 for ntfy JSON API
            self.assertEqual(payload["tags"], ["test"])

            events = mgr.audit_log.recent()
            self.assertEqual(events[0]["event"], "notification_sent")
            self.assertEqual(events[0]["source"], "notification_manager")
            self.assertTrue(events[0]["success"])
            history = mgr.recent(limit=5)
            self.assertEqual(history[0]["event"], "notification_sent")
            self.assertEqual(history[0]["title"], "Cupón")

    def test_send_with_all_options(self):
        mgr = NotificationManager(config_path=self.config_path)
        mgr.update_config({"enabled": True, "topic": "secret123"})

        with patch("notification_manager.requests.post") as mock_post:
            mock_response = MagicMock()
            mock_response.raise_for_status.return_value = None
            mock_post.return_value = mock_response

            mgr.send(
                "Multi-tag message",
                title="Alert",
                priority="max",
                tags=["bell", "warning"],
                click_url="https://example.com",
                attach_url="https://example.com/img.png",
            )

            payload = json.loads(mock_post.call_args[1]["data"].decode("utf-8"))
            self.assertEqual(payload["topic"], "secret123")
            self.assertEqual(payload["tags"], ["bell", "warning"])
            self.assertEqual(payload["click"], "https://example.com")
            self.assertEqual(payload["attach"], "https://example.com/img.png")

    def test_send_topic_override(self):
        mgr = NotificationManager(config_path=self.config_path)
        mgr.update_config({"enabled": True, "topic": "milumo-cupones-ds"})

        with patch("notification_manager.requests.post") as mock_post:
            mock_response = MagicMock()
            mock_response.raise_for_status.return_value = None
            mock_post.return_value = mock_response

            result = mgr.send(
                "Tocaron el interfon",
                title="Interfon",
                topic="casa",
                server_url="https://ntfy.sh",
            )
            self.assertTrue(result)
            payload = json.loads(mock_post.call_args[1]["data"].decode("utf-8"))
            self.assertEqual(payload["topic"], "casa")
            self.assertEqual(payload["message"], "Tocaron el interfon")
            self.assertEqual(payload["title"], "Interfon")

        # Without the override, the global topic is used.
        with patch("notification_manager.requests.post") as mock_post:
            mock_response = MagicMock()
            mock_response.raise_for_status.return_value = None
            mock_post.return_value = mock_response

            mgr.send("Hola")
            payload = json.loads(mock_post.call_args[1]["data"].decode("utf-8"))
            self.assertEqual(payload["topic"], "milumo-cupones-ds")

    def test_send_topic_override_server_url(self):
        mgr = NotificationManager(config_path=self.config_path)
        mgr.update_config({"enabled": True, "topic": "global"})

        with patch("notification_manager.requests.post") as mock_post:
            mock_response = MagicMock()
            mock_response.raise_for_status.return_value = None
            mock_post.return_value = mock_response

            mgr.send("test", topic="casa", server_url="https://custom.ntfy.sh")
            url = mock_post.call_args[0][0]
            self.assertTrue(url.startswith("https://custom.ntfy.sh"))

    def test_send_handles_request_failure(self):
        mgr = NotificationManager(config_path=self.config_path)
        mgr.update_config({"enabled": True, "topic": "test"})

        with patch("notification_manager.requests.post") as mock_post:
            mock_post.side_effect = Exception("Connection error")
            result = mgr.send("fail")
            self.assertFalse(result)
            events = mgr.audit_log.recent()
            self.assertEqual(events[0]["event"], "notification_failed")
            self.assertEqual(events[0]["error"], "Connection error")

    def test_update_config_validates_keys(self):
        mgr = NotificationManager(config_path=self.config_path)
        mgr.update_config({
            "enabled": True,
            "server_url": "https://custom.ntfy.sh",
            "topic": "my-topic",
            "default_priority": "max",
            "default_tags": ["alert"],
            "invalid_key": "ignored",
        })
        self.assertTrue(mgr.config["enabled"])
        self.assertEqual(mgr.config["server_url"], "https://custom.ntfy.sh")
        self.assertNotIn("invalid_key", mgr.get_config())

    def test_get_config_returns_copy(self):
        mgr = NotificationManager(config_path=self.config_path)
        mgr.update_config({"enabled": True, "topic": "test"})
        cfg = mgr.get_config()
        cfg["topic"] = "modified"
        self.assertEqual(mgr.config["topic"], "test")


if __name__ == "__main__":
    unittest.main()
