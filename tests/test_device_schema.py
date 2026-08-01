import unittest

from device_schema import validate_devices_config


class DeviceSchemaTests(unittest.TestCase):
    def test_new_command_types_are_valid(self):
        config = {
            "alexa_devices": [
                {
                    "name": "TV",
                    "type": "tv",
                    "commands": {
                        "on": {"type": "vlc", "url": "http://tv/on"},
                        "off": {"type": "shutdown_scheduler", "default_url": "http://tv/off"},
                    },
                    "members": [],
                },
                {
                    "name": "Aviso",
                    "type": "switch",
                    "commands": {
                        "on": {"type": "alexa_say", "message": "La cena está lista"},
                        "off": {"type": "alexa_say", "message": ""},
                    },
                    "members": [],
                },
            ]
        }
        self.assertEqual(validate_devices_config(config), [])

    def test_validation_reports_cli_rules(self):
        config = {
            "alexa_devices": [
                {
                    "name": "Lamp",
                    "type": "not-a-device",
                    "commands": {
                        "on": {"type": "alexa_say", "message": ""},
                        "off": {"type": "unknown"},
                    },
                    "members": [{"kind": "invalid", "id": "x"}],
                },
                {
                    "name": "lamp",
                    "type": "switch",
                    "commands": {"on": "lamp.mp3"},
                    "members": [],
                },
            ]
        }
        errors = validate_devices_config(config)
        self.assertTrue(any("invalid type" in error for error in errors))
        self.assertTrue(any("duplicate name" in error for error in errors))
        self.assertTrue(any("unsupported type" in error for error in errors))
        self.assertTrue(any("invalid kind" in error for error in errors))
        self.assertTrue(any("empty message" in error for error in errors))

    def test_group_member_string_legacy_format_remains_valid(self):
        config = {
            "alexa_devices": [
                {
                    "name": "Kitchen",
                    "type": "light",
                    "commands": {"on": "kitchen.mp3"},
                    "members": [],
                },
                {
                    "name": "All",
                    "type": "group",
                    "commands": {},
                    "members": ["Kitchen", {"kind": "hue", "id": "1"}],
                }
            ]
        }
        # The runtime supports legacy strings and direct Hue members.
        self.assertEqual(validate_devices_config(config), [])

    def test_group_member_reference_is_case_insensitive(self):
        config = {
            "alexa_devices": [
                {
                    "name": "Cocina",
                    "type": "light",
                    "commands": {"on": "cocina.mp3"},
                    "members": [],
                },
                {
                    "name": "Cena",
                    "type": "group",
                    "commands": {},
                    "members": [{"kind": "rest", "id": "cocina"}],
                },
            ]
        }
        self.assertEqual(validate_devices_config(config), [])

    def test_group_member_reference_reports_unknown_device(self):
        config = {
            "alexa_devices": [
                {
                    "name": "Cena",
                    "type": "group",
                    "commands": {},
                    "members": [{"kind": "rest", "id": "No Existe"}],
                }
            ]
        }
        errors = validate_devices_config(config)
        self.assertTrue(any("unknown device 'No Existe'" in error for error in errors))

    def test_mixed_say_and_trigger_commands_are_warning(self):
        warnings = []
        config = {
            "alexa_devices": [
                {
                    "name": "Aviso",
                    "type": "switch",
                    "commands": {
                        "on": {"type": "alexa_say", "message": "Hola"},
                        "off": {"type": "alexa_trigger"},
                    },
                    "members": [],
                }
            ]
        }
        self.assertEqual(validate_devices_config(config, warnings=warnings), [])
        self.assertTrue(any("mix alexa_say and alexa_trigger" in warning for warning in warnings))

    def test_tuya_datapoint_device_needs_no_legacy_commands(self):
        config = {
            "alexa_devices": [{
                "name": "Ventana",
                "type": "light",
                "tuya_device_id": "device-1",
                "tuya_switch_code": "switch_1",
                "alexa_exclude": True,
                "commands": {},
                "members": [],
            }]
        }
        self.assertEqual(validate_devices_config(config), [])

    def test_tuya_ir_device_requires_remote_metadata(self):
        config = {
            "alexa_devices": [{
                "name": "Samsung",
                "type": "tv",
                "tuya_device_id": "ir-1",
                "tuya_ir_remote_id": "remote-1",
                "tuya_ir_category_id": 2,
                "tuya_ir_key_on": "Power",
                "tuya_ir_key_off": "Power",
                "commands": {},
                "members": [],
            }]
        }
        self.assertEqual(validate_devices_config(config), [])

    def test_tv_channels_accept_url_and_browser_metadata(self):
        config = {
            "alexa_devices": [{
                "name": "Mac Pro",
                "type": "tv",
                "commands": {"on": {"type": "url", "url": "http://mac/on"}},
                "channels": {
                    "1": {
                        "type": "url",
                        "name": "YouTube Brave",
                        "url": "http://mac/remote/channel/one",
                        "headers": {"Authorization": "Bearer token"},
                        "aliases": ["YouTube-Brave", "youtube brave"],
                    }
                },
                "members": [],
            }]
        }
        self.assertEqual(validate_devices_config(config), [])

    def test_tv_channels_reject_malformed_aliases_and_headers(self):
        config = {
            "alexa_devices": [{
                "name": "Mac Pro",
                "type": "tv",
                "commands": {"on": {"type": "url", "url": "http://mac/on"}},
                "channels": {
                    "1": {
                        "url": "http://mac/channel",
                        "aliases": "YouTube-Brave",
                        "headers": {"Authorization": 123},
                    }
                },
                "members": [],
            }]
        }
        errors = validate_devices_config(config)
        self.assertTrue(any("aliases" in error for error in errors))
        self.assertTrue(any("headers" in error for error in errors))


if __name__ == "__main__":
    unittest.main()
