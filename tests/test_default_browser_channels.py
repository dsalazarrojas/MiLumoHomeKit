import unittest
from unittest.mock import patch

from alexa_device_manager import AlexaDevice
from rest_api_server import RestAPIServer


class FakeDeviceManager:
    def __init__(self):
        self.device = AlexaDevice(
            "Mac Pro",
            "tv",
            {"on": {"type": "url", "url": "http://mac/on"}},
        )

    def get_devices(self):
        return [self.device]

    def update_device(self, name, channels=None, **_kwargs):
        if name != self.device.name:
            return False
        self.device.channels = channels or {}
        return True


class FakeResponse:
    def raise_for_status(self):
        return None

    def json(self):
        return {
            "version": 1,
            "channels": [
                {
                    "number": "1",
                    "name": "YouTube Brave",
                    "shortcutId": "shortcut-1",
                    "path": "/remote/channel/shortcut-1",
                    "aliases": ["YouTube-Brave"],
                },
                {
                    "number": "2",
                    "name": "External URL",
                    "shortcutId": "shortcut-2",
                    "path": "https://example.invalid/should-not-import",
                },
            ],
        }


class DefaultBrowserChannelImportTests(unittest.TestCase):
    def test_import_reads_channels_into_existing_tv_and_ignores_external_paths(self):
        manager = FakeDeviceManager()
        server = RestAPIServer(alexa_device_manager=manager, port=0, host="127.0.0.1")
        client = server.app.test_client()

        with patch("rest_api_server.requests.get", return_value=FakeResponse()) as request:
            response = client.post(
                "/integrations/default-browser/import",
                json={
                    "base_url": "http://mac-pro:8090",
                    "token": "remote-token",
                    "device_name": "Mac Pro",
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["channel_count"], 1)
        self.assertEqual(manager.device.channels["1"]["name"], "YouTube Brave")
        self.assertEqual(
            manager.device.channels["1"]["url"],
            "http://mac-pro:8090/remote/channel/shortcut-1",
        )
        request.assert_called_once_with(
            "http://mac-pro:8090/remote/config",
            headers={"Authorization": "Bearer remote-token"},
            timeout=10,
        )


if __name__ == "__main__":
    unittest.main()
