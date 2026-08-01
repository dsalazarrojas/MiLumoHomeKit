import unittest
from unittest.mock import Mock

from pyhap.characteristic import CharacteristicError

from alexa_accessory import AlexaSwitch
from alexa_device_manager import AlexaDevice


class AlexaGroupAccessoryTests(unittest.TestCase):
    def make_accessory(self, device):
        accessory = AlexaSwitch.__new__(AlexaSwitch)
        accessory.alexa_device = device
        accessory.current_state = False
        accessory._execute_alexa_command = Mock(return_value=True)
        return accessory

    def test_commandless_group_is_forwarded_to_device_manager(self):
        device = AlexaDevice(
            name="Baño",
            type="group",
            commands={},
            members=[
                {"kind": "hue", "id": "2"},
                {"kind": "rest", "id": "Taza"},
            ],
        )
        accessory = self.make_accessory(device)

        accessory._set_on_callback(True)

        accessory._execute_alexa_command.assert_called_once_with("on")
        self.assertTrue(accessory.current_state)

    def test_commandless_non_group_is_still_rejected(self):
        device = Mock()
        device.name = "Broken"
        device.tuya_device_id = None
        device.has_command.return_value = False
        device.is_group.return_value = False
        accessory = self.make_accessory(device)

        with self.assertRaises(CharacteristicError):
            accessory._set_on_callback(True)

        accessory._execute_alexa_command.assert_not_called()


if __name__ == "__main__":
    unittest.main()
