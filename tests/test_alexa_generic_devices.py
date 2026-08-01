import unittest

from alexa_device_manager import AlexaDevice
from alexa_smarthome import AlexaSmartHomeBridge


class FakeManager:
    def __init__(self):
        self.devices = [
            AlexaDevice("VLC Playback", "switch", {"on": "on.mp3", "off": "off.mp3"}),
            AlexaDevice(
                "Mac Pro",
                "tv",
                {"on": {"type": "url", "url": "http://mac/on"}},
                channels={
                    "1": {"name": "YouTube Brave", "url": "http://mac/youtube", "aliases": ["YouTube-Brave"]},
                    "2": {"name": "TikTok Chrome", "url": "http://mac/tiktok", "aliases": ["TikTok-Chrome"]},
                },
            ),
        ]
        self.state = False
        self.channel = None

    def get_devices(self):
        return self.devices

    def execute_alexa_command(self, name, command):
        self.state = command == "on"
        return name == "VLC Playback"

    def get_device_state(self, name):
        return self.state if name == "VLC Playback" else None

    def execute_channel(self, name, candidates):
        if name != "Mac Pro":
            return None
        normalized = {str(candidate).replace("-", "").replace(" ", "").casefold() for candidate in candidates}
        for number, config in self.devices[1].channels.items():
            names = {number, config["name"], *config["aliases"]}
            if normalized.intersection({value.replace("-", "").replace(" ", "").casefold() for value in names}):
                self.channel = number
                return number, config
        return None

    def execute_channel_step(self, name, step):
        if name != "Mac Pro":
            return None
        number = "1" if step > 0 else "2"
        self.channel = number
        return number, self.devices[1].channels[number]


class AlexaGenericEndpointTests(unittest.TestCase):
    def setUp(self):
        self.manager = FakeManager()
        self.bridge = AlexaSmartHomeBridge(None, alexa_device_provider=self.manager.get_devices)
        self.endpoint_id = self.bridge.preview_endpoints()[0]["endpointId"]

    def directive(self, namespace, name):
        return {"directive": {"header": {"namespace": namespace, "name": name, "payloadVersion": "3"}, "endpoint": {"endpointId": self.endpoint_id}}}

    def test_generic_device_is_discovered_and_can_turn_on(self):
        response, status = self.bridge.handle_directive(self.directive("Alexa.PowerController", "TurnOn"))
        self.assertEqual(status, 200)
        self.assertTrue(self.manager.state)
        self.assertEqual(response["event"]["header"]["name"], "Response")

    def test_generic_device_reports_state(self):
        self.manager.state = True
        response, status = self.bridge.handle_directive(self.directive("Alexa", "ReportState"))
        self.assertEqual(status, 200)
        self.assertEqual(response["context"]["properties"][0]["value"], "ON")

    def test_report_state_unknown_endpoint_returns_error_not_500(self):
        """Stale Alexa endpoints must not crash with unpack errors."""
        directive = self.directive("Alexa", "ReportState")
        directive["directive"]["endpoint"]["endpointId"] = "milumo-device:does-not-exist"
        response, status = self.bridge.handle_directive(directive)
        self.assertEqual(status, 404)
        self.assertEqual(response["event"]["header"]["name"], "ErrorResponse")
        self.assertEqual(response["event"]["payload"]["type"], "NO_SUCH_ENDPOINT")

    def test_tv_without_channels_still_discovers_as_tv(self):
        bare_tv = AlexaDevice(
            "MacStudioDaniel",
            "tv",
            {"on": {"type": "url", "url": "http://studio/on"}, "off": {"type": "url", "url": "http://studio/off"}},
        )
        bridge = AlexaSmartHomeBridge(None, alexa_device_provider=lambda: [bare_tv])
        endpoint = bridge.preview_endpoints()[0]
        self.assertEqual(endpoint["displayCategories"], ["TV"])
        interfaces = {capability["interface"] for capability in endpoint["capabilities"]}
        self.assertIn("Alexa.PowerController", interfaces)
        self.assertNotIn("Alexa.ChannelController", interfaces)

    def test_discover_records_last_discovery_status(self):
        response, status = self.bridge.handle_directive(self.directive("Alexa.Discovery", "Discover"))
        self.assertEqual(status, 200)
        self.assertEqual(response["event"]["header"]["name"], "Discover.Response")
        discovery = self.bridge.get_discovery_status()
        self.assertIsNotNone(discovery["last_at"])
        self.assertEqual(discovery["endpoint_count"], 2)
        self.assertEqual(discovery["tv_count"], 1)
        names = {item["friendlyName"] for item in discovery["endpoints"]}
        self.assertIn("Mac Pro", names)
        self.assertIn("VLC Playback", names)

    def test_alexa_exclude_hides_duplicate_but_keeps_trigger(self):
        excluded = AlexaDevice(
            "Angel", "light",
            {"on": {"type": "alexa_trigger"}, "off": {"type": "alexa_trigger"}},
            alexa_exclude=True,
        )

        class Gateway:
            def build_trigger_endpoints(self, devices):
                return [{"friendlyName": f"{d.name} Trigger"} for d in devices if d.is_trigger_command("on")]

        bridge = AlexaSmartHomeBridge(
            None,
            alexa_device_provider=lambda: [*self.manager.devices, excluded],
            event_gateway_client=Gateway(),
        )
        names = [endpoint.get("friendlyName") for endpoint in bridge.preview_endpoints()]
        self.assertIn("VLC Playback", names)
        self.assertNotIn("Angel", names)
        self.assertIn("Angel Trigger", names)

    def test_tv_discovery_exposes_channel_controller(self):
        endpoint = next(item for item in self.bridge.preview_endpoints() if item["friendlyName"] == "Mac Pro")
        self.assertEqual(endpoint["displayCategories"], ["TV"])
        interfaces = {capability["interface"] for capability in endpoint["capabilities"]}
        self.assertIn("Alexa.ChannelController", interfaces)

    def test_change_channel_accepts_published_name_and_alias(self):
        endpoint = next(item for item in self.bridge.preview_endpoints() if item["friendlyName"] == "Mac Pro")
        directive = self.directive("Alexa.ChannelController", "ChangeChannel")
        directive["directive"]["endpoint"]["endpointId"] = endpoint["endpointId"]
        directive["directive"]["payload"] = {
            "channel": {"callSign": "TikTok-Chrome"},
            "channelMetadata": {"name": "TikTok Chrome"},
        }
        response, status = self.bridge.handle_directive(directive)
        self.assertEqual(status, 200)
        self.assertEqual(self.manager.channel, "2")
        channel_property = next(
            prop for prop in response["context"]["properties"]
            if prop["namespace"] == "Alexa.ChannelController"
        )
        self.assertEqual(channel_property["value"]["number"], "2")

    def test_skip_channels_moves_to_next_channel(self):
        endpoint = next(item for item in self.bridge.preview_endpoints() if item["friendlyName"] == "Mac Pro")
        directive = self.directive("Alexa.ChannelController", "SkipChannels")
        directive["directive"]["endpoint"]["endpointId"] = endpoint["endpointId"]
        directive["directive"]["payload"] = {"channelCount": 1}
        response, status = self.bridge.handle_directive(directive)
        self.assertEqual(status, 200)
        self.assertEqual(self.manager.channel, "1")
