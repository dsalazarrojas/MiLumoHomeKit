import unittest
from unittest.mock import Mock, patch

from device_drivers import ShutdownSchedulerDriver, VLCDriver


class DeviceDriverTests(unittest.TestCase):
    @patch("device_drivers.requests.get")
    def test_vlc_uses_idempotent_pause_command(self, get):
        get.side_effect = [Mock(raise_for_status=Mock()), Mock(raise_for_status=Mock(), json=lambda: {"state": "paused"})]
        result = VLCDriver({"url": "http://vlc:8080", "password": "pw"}).set_power(False)
        self.assertTrue(result.success)
        self.assertEqual(get.call_args_list[0].kwargs["params"]["command"], "pl_forcepause")

    @patch("device_drivers.requests.post")
    def test_shutdown_default_action_is_only_called_for_off(self, post):
        post.return_value.raise_for_status = Mock()
        driver = ShutdownSchedulerDriver({"default_url": "http://mac/default", "token": "x"})
        self.assertTrue(driver.set_power(True).success)
        post.assert_not_called()
        self.assertTrue(driver.set_power(False).success)
        post.assert_called_once_with("http://mac/default", headers={"Authorization": "Bearer x"}, timeout=8.0)

