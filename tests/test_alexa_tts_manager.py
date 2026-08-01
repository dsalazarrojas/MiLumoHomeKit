import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

from alexa_tts_manager import AlexaTTSManager


class TestAlexaTTSManager(unittest.TestCase):
    def setUp(self):
        self.tmpdir = Path(tempfile.mkdtemp())
        self.config_path = self.tmpdir / "alexa_tts.json"
        # Create a dummy speak.js for path checks
        self.script_dir = self.tmpdir / "scripts" / "alexa-tts"
        self.script_dir.mkdir(parents=True, exist_ok=True)
        self.script_path = self.script_dir / "speak.js"
        self.script_path.write_text("#!/usr/bin/env node\nconsole.log('{}')")
        self.script_path.chmod(0o755)

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _make_manager(self, **kwargs):
        mgr = AlexaTTSManager(
            script_path=self.script_path,
            config_path=self.config_path,
        )
        mgr.node_path = "/usr/bin/node"  # fake node availability
        mgr.update_config({
            "enabled": True,
            "email": "test@example.com",
            "password": "secret",
            "default_device": "Echo Dot",
        })
        for k, v in kwargs.items():
            mgr.update_config({k: v})
        return mgr

    def test_creates_default_config_when_missing(self):
        self.assertFalse(self.config_path.exists())
        mgr = AlexaTTSManager(config_path=self.config_path, script_path=self.script_path)
        self.assertTrue(self.config_path.exists())
        self.assertFalse(mgr.is_available())

    def test_is_available(self):
        mgr = self._make_manager()
        self.assertTrue(mgr.is_available())

    def test_not_available_when_disabled(self):
        mgr = self._make_manager(enabled=False)
        self.assertFalse(mgr.is_available())

    def test_not_available_without_credentials(self):
        mgr = self._make_manager()
        # Point cookie_path at a non-existent file so a real workspace cookie
        # (config/alexa_tts_cookie.json) cannot make this available by accident.
        mgr.update_config({
            "email": "",
            "password": "",
            "cookie_path": str(self.tmpdir / "missing_cookie.json"),
        })
        self.assertFalse(mgr.is_available())

    def test_speak_success(self):
        mgr = self._make_manager()
        with patch("alexa_tts_manager.subprocess.run") as mock_run:
            mock_result = MagicMock()
            mock_result.stdout = json.dumps({"success": True})
            mock_result.stderr = ""
            mock_run.return_value = mock_result

            result = mgr.speak("Hello world")
            self.assertTrue(result)

            mock_run.assert_called_once()
            call_args = mock_run.call_args
            self.assertEqual(call_args[0][0][0], "/usr/bin/node")
            self.assertTrue(call_args[0][0][1].endswith("speak.js"))
            input_data = json.loads(call_args[1]["input"])
            self.assertEqual(input_data["text"], "Hello world")
            self.assertEqual(input_data["device"], "Echo Dot")

    def test_speak_failure(self):
        mgr = self._make_manager()
        with patch("alexa_tts_manager.subprocess.run") as mock_run:
            mock_result = MagicMock()
            mock_result.stdout = json.dumps({"success": False, "error": "Auth failed"})
            mock_result.stderr = ""
            mock_run.return_value = mock_result

            result = mgr.speak("test")
            self.assertFalse(result)

    def test_speak_timeout(self):
        mgr = self._make_manager()
        with patch("alexa_tts_manager.subprocess.run") as mock_run:
            import subprocess
            mock_run.side_effect = subprocess.TimeoutExpired(cmd="node", timeout=30)
            result = mgr.speak("test")
            self.assertFalse(result)

    def test_speak_no_node(self):
        mgr = self._make_manager()
        mgr.node_path = None
        result = mgr.speak("test")
        self.assertFalse(result)

    def test_speak_custom_device(self):
        mgr = self._make_manager()
        with patch("alexa_tts_manager.subprocess.run") as mock_run:
            mock_result = MagicMock()
            mock_result.stdout = json.dumps({"success": True})
            mock_result.stderr = ""
            mock_run.return_value = mock_result

            mgr.speak("Hi", device="Living Room Echo")
            input_data = json.loads(mock_run.call_args[1]["input"])
            self.assertEqual(input_data["device"], "Living Room Echo")

    def test_get_status(self):
        mgr = self._make_manager()
        status = mgr.get_status()
        self.assertTrue(status["available"])
        self.assertTrue(status["configured"])
        self.assertTrue(status["node_installed"])

    def test_get_config_hides_password(self):
        mgr = self._make_manager()
        cfg = mgr.get_config()
        self.assertEqual(cfg["password"], "********")

    def test_update_config_validates_keys(self):
        mgr = self._make_manager()
        mgr.update_config({"invalid_key": "ignored", "language": "es-MX"})
        self.assertEqual(mgr.config["language"], "es-MX")
        self.assertNotIn("invalid_key", mgr.config)

    def test_bluetooth_legacy_key_sync(self):
        mgr = self._make_manager()
        mgr.update_config({"bluetooth": True})
        self.assertTrue(mgr.config["bluetooth"])
        self.assertTrue(mgr.config["bluestooth"])
        payload_keys = mgr._build_payload(text="hi")
        self.assertTrue(payload_keys["bluetooth"])
        self.assertIn("cookie_path", payload_keys)

    def test_available_with_cookie_only(self):
        cookie = self.tmpdir / "cookie.json"
        cookie.write_text("{}")
        mgr = self._make_manager()
        mgr.update_config({
            "email": "",
            "password": "",
            "cookie_path": str(cookie),
        })
        self.assertTrue(mgr.is_available())


if __name__ == "__main__":
    unittest.main()
