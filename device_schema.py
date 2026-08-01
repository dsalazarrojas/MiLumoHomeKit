"""Shared schema and validation rules for MiLumo device configuration.

This module is deliberately independent of the CLI, Flask, HomeKit, and
Raspberry Pi integrations.  All writers of ``config/devices.json`` should use
these rules so a configuration created through one interface is accepted by
the others.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Set


VALID_DEVICE_TYPES = frozenset({"light", "switch", "tv", "fan", "outlet", "group"})
# ``hue`` is used by the combined bridge for direct Hue group members.
VALID_MEMBER_KINDS = frozenset({"rest", "group", "alexa", "milumo", "hue"})
VALID_COMMAND_TYPES = frozenset(
    {"url", "alexa_trigger", "alexa_say", "vlc", "shutdown_scheduler"}
)


def _validate_channels(
    channels: Any,
    errors: List[str],
    index: int,
    display_name: str,
) -> None:
    """Validate the optional Alexa ChannelController channel map."""
    if channels is None:
        return
    if not isinstance(channels, dict):
        _error(errors, index, display_name, "'channels' must be a dictionary")
        return

    for channel_key, channel in channels.items():
        location = f"channel '{channel_key}'"
        if not isinstance(channel_key, str) or not channel_key.strip():
            _error(errors, index, display_name, f"{location} must use a non-empty string key")
        if not isinstance(channel, dict):
            _error(errors, index, display_name, f"{location} must be an object")
            continue
        if not isinstance(channel.get("url"), str) or not channel["url"].strip():
            _error(errors, index, display_name, f"{location} must have a non-empty string 'url'")
        if "name" in channel and (
            not isinstance(channel.get("name"), str) or not channel["name"].strip()
        ):
            _error(errors, index, display_name, f"{location} 'name' must be a non-empty string")
        headers = channel.get("headers")
        if headers is not None:
            if not isinstance(headers, dict) or not all(
                isinstance(key, str) and isinstance(value, str)
                for key, value in headers.items()
            ):
                _error(errors, index, display_name, f"{location} 'headers' must map strings to strings")
        aliases = channel.get("aliases")
        if aliases is not None and (
            not isinstance(aliases, list)
            or not all(isinstance(alias, str) and alias.strip() for alias in aliases)
        ):
            _error(errors, index, display_name, f"{location} 'aliases' must be a list of non-empty strings")


def _error(errors: List[str], index: int, name: str, message: str) -> None:
    errors.append(f"[{index}] '{name}': {message}")


def validate_devices_config(config: Any, warnings: Optional[List[str]] = None) -> List[str]:
    """Return all structural validation errors in a devices configuration.

    MP3 commands are represented by strings.  Object commands must use one of
    ``VALID_COMMAND_TYPES`` and satisfy the fields required by that driver.
    Live Echo-name verification remains outside this function because it needs
    Amazon connectivity and is handled by the CLI's ``validate`` command.
    """
    errors: List[str] = []
    warning_list = warnings if warnings is not None else []
    if not isinstance(config, dict):
        return ["Configuration must be a JSON object"]

    devices = config.get("alexa_devices")
    if not isinstance(devices, list):
        return ["'alexa_devices' must be a list"]

    seen_names: Set[str] = set()
    for index, device in enumerate(devices):
        if not isinstance(device, dict):
            errors.append(f"[{index}] device must be an object")
            continue

        raw_name = device.get("name", "")
        name = str(raw_name).strip() if raw_name is not None else ""
        display_name = name or f"<index {index}>"
        if not name:
            _error(errors, index, display_name, "missing 'name'")
            device_type = ""
        else:
            normalized_name = name.casefold()
            if normalized_name in seen_names:
                _error(errors, index, name, "duplicate name (case-insensitive)")
            seen_names.add(normalized_name)

            device_type = str(device.get("type", "")).strip().lower()
        if device_type not in VALID_DEVICE_TYPES:
            _error(errors, index, display_name, f"invalid type '{device_type}'")

        tuya_device_id = device.get("tuya_device_id")
        if tuya_device_id is not None and not isinstance(tuya_device_id, str):
            _error(errors, index, display_name, "'tuya_device_id' must be a string")

        tuya_switch_code = device.get("tuya_switch_code")
        if tuya_switch_code is not None and not isinstance(tuya_switch_code, str):
            _error(errors, index, display_name, "'tuya_switch_code' must be a string")

        tuya_ir_remote_id = device.get("tuya_ir_remote_id")
        if tuya_ir_remote_id is not None and not isinstance(tuya_ir_remote_id, str):
            _error(errors, index, display_name, "'tuya_ir_remote_id' must be a string")

        tuya_ir_category_id = device.get("tuya_ir_category_id")
        if tuya_ir_category_id is not None or tuya_ir_remote_id is not None:
            if not isinstance(tuya_device_id, str) or not tuya_device_id.strip():
                _error(errors, index, display_name, "IR devices must have a non-empty 'tuya_device_id'")
            if not isinstance(tuya_ir_category_id, int) or isinstance(tuya_ir_category_id, bool):
                _error(errors, index, display_name, "'tuya_ir_category_id' must be an integer for IR devices")
            if not isinstance(tuya_ir_remote_id, str) or not tuya_ir_remote_id.strip():
                _error(errors, index, display_name, "IR devices must have a non-empty 'tuya_ir_remote_id'")

        for field_name in ("tuya_ir_key_on", "tuya_ir_key_off"):
            field_value = device.get(field_name)
            if field_value is not None and not isinstance(field_value, (str, int)):
                _error(errors, index, display_name, f"'{field_name}' must be a string or integer")
        tuya_ir_raw = device.get("tuya_ir_raw", False)
        if not isinstance(tuya_ir_raw, bool):
            _error(errors, index, display_name, "'tuya_ir_raw' must be a boolean")
        for field_name in ("tuya_ir_key_id_on", "tuya_ir_key_id_off"):
            field_value = device.get(field_name)
            if field_value is not None and (not isinstance(field_value, int) or isinstance(field_value, bool)):
                _error(errors, index, display_name, f"'{field_name}' must be an integer")

        alexa_exclude = device.get("alexa_exclude", False)
        if not isinstance(alexa_exclude, bool):
            _error(errors, index, display_name, "'alexa_exclude' must be a boolean")

        commands = device.get("commands", {})
        _validate_channels(device.get("channels"), errors, index, display_name)
        members = device.get("members", [])
        has_tuya = bool(device.get("tuya_device_id"))
        if device_type != "group":
            if "commands" not in device:
                if not has_tuya:
                    _error(errors, index, display_name, "missing required field: commands")
            elif not isinstance(commands, dict):
                _error(errors, index, display_name, "commands must be a dictionary")
            elif not commands and not has_tuya:
                _error(errors, index, display_name, "must have at least one command")
        elif not isinstance(commands, dict):
            _error(errors, index, display_name, "group commands must be a dictionary")

        if not isinstance(members, list):
            _error(errors, index, display_name, "members must be a list")
        else:
            for member_index, member in enumerate(members):
                if isinstance(member, str):
                    if not member.strip():
                        _error(errors, index, display_name, f"member [{member_index}] is empty")
                    continue
                if not isinstance(member, dict):
                    _error(errors, index, display_name, f"member [{member_index}] must be a string or object")
                    continue
                member_id = member.get("id", member.get("name", ""))
                if not isinstance(member_id, str) or not member_id.strip():
                    _error(errors, index, display_name, f"member [{member_index}] missing 'id'")
                kind = str(member.get("kind", "rest")).strip().lower()
                if kind not in VALID_MEMBER_KINDS:
                    _error(errors, index, display_name, f"member [{member_index}] invalid kind '{kind}'")

        if isinstance(commands, dict):
            on_command = commands.get("on")
            off_command = commands.get("off")
            on_type = on_command.get("type", "").strip().lower() if isinstance(on_command, dict) else None
            off_type = off_command.get("type", "").strip().lower() if isinstance(off_command, dict) else None
            if {on_type, off_type} == {"alexa_say", "alexa_trigger"}:
                warning_list.append(
                    f"[{index}] '{display_name}': 'on' and 'off' mix alexa_say and alexa_trigger; "
                    "verify that this is intentional"
                )
            for command_name, command_value in commands.items():
                location = f"command '{command_name}'"
                if isinstance(command_value, str):
                    if not command_value.strip():
                        _error(errors, index, display_name, f"{location} MP3 filename is empty")
                    continue
                if not isinstance(command_value, dict):
                    _error(errors, index, display_name, f"{location} must be a string or object")
                    continue

                command_type = str(command_value.get("type", "")).strip().lower()
                if command_type not in VALID_COMMAND_TYPES:
                    _error(errors, index, display_name, f"{location} has unsupported type '{command_type}'")
                    continue
                if command_type == "url":
                    if not isinstance(command_value.get("url"), str) or not command_value["url"].strip():
                        _error(errors, index, display_name, f"{location} must have a non-empty string 'url'")
                elif command_type == "alexa_say":
                    if "message" not in command_value:
                        _error(errors, index, display_name, f"{location} alexa_say is missing 'message'")
                    elif not isinstance(command_value.get("message"), str):
                        _error(errors, index, display_name, f"{location} alexa_say 'message' must be a string")
                    elif command_name.casefold() == "on" and not command_value["message"].strip():
                        _error(errors, index, display_name, f"{location} alexa_say 'on' has empty message")
                elif command_type == "vlc":
                    if not isinstance(command_value.get("url"), str) or not command_value["url"].strip():
                        _error(errors, index, display_name, f"{location} VLC must have a non-empty string 'url'")
                elif command_type == "shutdown_scheduler":
                    scheduler_url = command_value.get("default_url") or command_value.get("url")
                    if not isinstance(scheduler_url, str) or not scheduler_url.strip():
                        _error(errors, index, display_name, f"{location} shutdown_scheduler must have 'default_url' or 'url'")

    # Internal group references are resolved by name at runtime. Validate
    # them here so a casing typo such as ``cocina`` vs ``Cocina`` cannot make
    # it into a deployed configuration and fail only when a group is used.
    names_by_casefold = {
        str(device.get("name", "")).strip().casefold()
        for device in devices
        if isinstance(device, dict) and str(device.get("name", "")).strip()
    }
    for index, device in enumerate(devices):
        if not isinstance(device, dict):
            continue
        group_name = str(device.get("name", "")).strip() or f"<index {index}>"
        members = device.get("members", [])
        if not isinstance(members, list):
            continue
        for member_index, member in enumerate(members):
            if isinstance(member, str):
                member_id = member.strip()
                kind = "rest"
            elif isinstance(member, dict):
                member_id = str(member.get("id", member.get("name", ""))).strip()
                kind = str(member.get("kind", "rest")).strip().lower()
            else:
                continue
            if kind not in {"rest", "group", "alexa", "milumo"} or not member_id:
                continue
            if member_id.casefold() not in names_by_casefold:
                _error(
                    errors,
                    index,
                    group_name,
                    f"member [{member_index}] references unknown device '{member_id}'",
                )
            elif member_id.casefold() == group_name.casefold():
                _error(
                    errors,
                    index,
                    group_name,
                    f"member [{member_index}] references the group itself",
                )

    return errors


def validate_or_raise(config: Dict[str, Any]) -> None:
    """Raise ``ValueError`` with all schema errors, if any exist."""
    errors = validate_devices_config(config)
    if errors:
        raise ValueError("Invalid devices configuration:\n- " + "\n- ".join(errors))


def validate_device_payload(device: Dict[str, Any], existing_devices: Optional[Iterable[Dict[str, Any]]] = None) -> List[str]:
    """Validate one add/update payload in the context of existing devices."""
    devices = list(existing_devices or [])
    return validate_devices_config({"alexa_devices": devices + [device]})
