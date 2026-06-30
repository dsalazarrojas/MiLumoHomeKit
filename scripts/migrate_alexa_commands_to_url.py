#!/usr/bin/env python3
"""
Switch selected Alexa device commands from local audio files to URL commands.

This script is intentionally separate from the running bridge. It lets you keep
the current MP3-based configuration until cutover time, then update only the
selected devices/commands while creating a rollback backup.
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Tuple


def load_json(path: Path) -> Dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def backup_file(path: Path) -> Path:
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_path = path.with_name(f"{path.stem}.backup_{timestamp}{path.suffix}")
    backup_path.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    return backup_path


def normalize_command_value(value: Any) -> Dict[str, str]:
    if isinstance(value, str):
        return {"type": "url", "url": value}
    if isinstance(value, dict) and value.get("type") == "url" and isinstance(value.get("url"), str):
        return {"type": "url", "url": value["url"]}
    raise ValueError(f"Unsupported command value: {value!r}")


def apply_mapping(
    config: Dict[str, Any],
    mapping: Dict[str, Any],
    allow_new_commands: bool,
) -> Tuple[Dict[str, Any], int]:
    devices_by_name = {
        str(device.get("name")): device
        for device in config.get("alexa_devices", [])
        if isinstance(device, dict) and device.get("name")
    }
    updates = 0

    raw_devices = mapping.get("devices")
    if not isinstance(raw_devices, dict):
        raise ValueError("Mapping file must contain a top-level 'devices' object.")

    for device_name, command_map in raw_devices.items():
        if device_name not in devices_by_name:
            raise ValueError(f"Device '{device_name}' was not found in the target config.")
        if not isinstance(command_map, dict):
            raise ValueError(f"Device mapping for '{device_name}' must be an object.")

        device = devices_by_name[device_name]
        commands = device.setdefault("commands", {})
        if not isinstance(commands, dict):
            raise ValueError(f"Device '{device_name}' has an invalid 'commands' value.")

        for command_name, command_value in command_map.items():
            if command_name not in commands and not allow_new_commands:
                raise ValueError(
                    f"Command '{command_name}' does not exist on '{device_name}'. "
                    "Use --allow-new-commands if you intend to add it."
                )
            commands[command_name] = normalize_command_value(command_value)
            updates += 1

    return config, updates


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Convert selected Alexa device commands from MP3 to URL commands."
    )
    parser.add_argument(
        "--config",
        default="config/devices.json",
        help="Path to devices.json (default: config/devices.json)",
    )
    parser.add_argument(
        "--mapping",
        required=True,
        help="Path to mapping JSON file describing device command URL replacements",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate and print the proposed config without writing changes",
    )
    parser.add_argument(
        "--allow-new-commands",
        action="store_true",
        help="Allow adding commands that do not already exist on the target device",
    )
    args = parser.parse_args()

    config_path = Path(args.config)
    mapping_path = Path(args.mapping)

    if not config_path.is_file():
        raise SystemExit(f"Config file not found: {config_path}")
    if not mapping_path.is_file():
        raise SystemExit(f"Mapping file not found: {mapping_path}")

    config = load_json(config_path)
    mapping = load_json(mapping_path)
    updated_config, updates = apply_mapping(
        config=config,
        mapping=mapping,
        allow_new_commands=args.allow_new_commands,
    )

    if args.dry_run:
        print(json.dumps(updated_config, indent=2, ensure_ascii=False))
        print(f"\nDry run complete. {updates} command mapping(s) would be updated.")
        return 0

    backup_path = backup_file(config_path)
    with config_path.open("w", encoding="utf-8") as handle:
        json.dump(updated_config, handle, indent=2, ensure_ascii=False)
        handle.write("\n")

    print(f"Updated {updates} command mapping(s) in {config_path}")
    print(f"Rollback backup created at {backup_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
