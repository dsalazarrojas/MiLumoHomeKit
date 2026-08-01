#!/usr/bin/env python3
"""Read-only Philips Hue and Tuya inventory check for device additions.

Run this from the MiLumoHomeKit project, preferably on the Raspberry Pi:

    uv run --no-sync python scripts/check_device_inventory.py
    uv run --no-sync python scripts/check_device_inventory.py --tuya-only --name taza
    uv run --no-sync python scripts/check_device_inventory.py --tuya-only --tuya-id DEVICE_ID

The script never changes configuration and never sends device commands.
"""

from __future__ import annotations

import argparse
import json
import logging
import socket
import sys
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import urlparse

import requests


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from tuya_client import TuyaClient  # noqa: E402


def load_json(path: Path) -> Dict[str, Any]:
    try:
        with path.open(encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError as exc:
        raise RuntimeError(f"configuration file not found: {path}") from exc
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"could not read {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise RuntimeError(f"configuration must be a JSON object: {path}")
    return data


def matches_name(name: str, wanted: Optional[str]) -> bool:
    return not wanted or wanted.casefold() in name.casefold()


def discover_hue_cloud(timeout: float) -> List[str]:
    """Return bridge IPs reported by Philips' discovery service."""
    try:
        response = requests.get("https://discovery.meethue.com/", timeout=timeout)
        response.raise_for_status()
        payload = response.json()
    except (requests.RequestException, ValueError):
        return []
    if not isinstance(payload, list):
        return []
    return [
        str(item.get("internalipaddress", "")).strip()
        for item in payload
        if isinstance(item, dict) and str(item.get("internalipaddress", "")).strip()
    ]


def discover_hue_ssdp(timeout: float) -> List[str]:
    """Discover local UPnP candidates; Hue API validation happens afterward."""
    request = (
        "M-SEARCH * HTTP/1.1\r\n"
        "HOST: 239.255.255.250:1900\r\n"
        'MAN: "ssdp:discover"\r\n'
        "MX: 2\r\n"
        "ST: upnp:rootdevice\r\n\r\n"
    ).encode("ascii")
    locations: List[str] = []
    deadline = time.monotonic() + timeout
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        sock.settimeout(min(0.4, timeout))
        sock.sendto(request, ("239.255.255.250", 1900))
        while time.monotonic() < deadline:
            try:
                raw, _ = sock.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                break
            for line in raw.decode("latin-1", errors="ignore").splitlines():
                if line.lower().startswith("location:"):
                    locations.append(line.split(":", 1)[1].strip())
    except OSError:
        return []
    finally:
        sock.close()

    ips: List[str] = []
    for location in locations:
        host = urlparse(location).hostname
        if host and host not in ips:
            ips.append(host)
    return ips


def hue_candidates(saved_ip: str, timeout: float) -> List[Tuple[str, str]]:
    candidates: List[Tuple[str, str]] = []

    def add(ip: str, source: str) -> None:
        ip = ip.strip()
        if ip and all(existing_ip != ip for existing_ip, _ in candidates):
            candidates.append((ip, source))

    add(saved_ip, "saved configuration")
    for ip in discover_hue_ssdp(min(timeout, 3.0)):
        add(ip, "local SSDP")
    for ip in discover_hue_cloud(timeout):
        add(ip, "Philips cloud discovery")
    return candidates


def fetch_hue_lights(ip: str, username: str, timeout: float) -> List[Dict[str, Any]]:
    try:
        response = requests.get(f"http://{ip}/api/{username}/lights", timeout=timeout)
        response.raise_for_status()
        payload = response.json()
    except requests.RequestException as exc:
        # Do not include the URL: it contains the Hue API username.
        raise RuntimeError(f"connection failed ({exc.__class__.__name__})") from exc
    except ValueError as exc:
        raise RuntimeError("bridge returned invalid JSON") from exc

    if isinstance(payload, list):
        description = "Hue API rejected the saved username"
        if payload and isinstance(payload[0], dict):
            description = str(payload[0].get("error", {}).get("description", description))
        raise RuntimeError(description)
    if not isinstance(payload, dict):
        raise RuntimeError("unexpected Hue API response")

    lights: List[Dict[str, Any]] = []
    for light_id, raw in payload.items():
        if not isinstance(raw, dict):
            continue
        state = raw.get("state") if isinstance(raw.get("state"), dict) else {}
        lights.append({
            "id": str(light_id),
            "name": str(raw.get("name", "")),
            "on": bool(state.get("on", False)),
            "reachable": bool(state.get("reachable", True)),
        })
    return lights


def check_hue(config_dir: Path, wanted: Optional[str], timeout: float) -> bool:
    print("Philips Hue")
    print("------------")
    try:
        config = load_json(config_dir / "hue_config.json")
        username = str(config.get("username", "")).strip()
        saved_ip = str(config.get("bridge_ip", "")).strip()
        if not username:
            raise RuntimeError("hue_config.json has no API username; pair the bridge first")
    except RuntimeError as exc:
        print(f"ERROR: {exc}\n")
        return False

    candidates = hue_candidates(saved_ip, timeout)
    if not candidates:
        print("ERROR: no Hue bridge candidates found via saved config, SSDP, or cloud discovery\n")
        return False

    failures: List[str] = []
    for ip, source in candidates:
        try:
            lights = fetch_hue_lights(ip, username, timeout)
        except RuntimeError as exc:
            failures.append(f"{ip} ({source}): {exc}")
            continue

        print(f"Bridge: {ip} ({source})")
        if saved_ip and ip != saved_ip:
            print(f"WARNING: saved bridge IP is {saved_ip}; run hue_bridge_recovery.sh before updating config")
        selected = [light for light in lights if matches_name(light["name"], wanted)]
        if not selected:
            print(f"No Hue lights matched {wanted!r}. Available: {len(lights)}")
            print()
            return False
        for light in selected:
            print(
                f"  {light['name']}\tid={light['id']}\t"
                f"reachable={str(light['reachable']).lower()}\ton={str(light['on']).lower()}"
            )
            print(f'    group member: {{"kind": "hue", "id": "{light["id"]}"}}')
        print()
        return True

    print("ERROR: candidates were found, but none accepted the saved Hue credentials:")
    for failure in failures:
        print(f"  - {failure}")
    print()
    return False


def configured_tuya_names(config_dir: Path) -> Dict[str, List[str]]:
    try:
        config = load_json(config_dir / "devices.json")
    except RuntimeError:
        return {}
    result: Dict[str, List[str]] = {}
    for device in config.get("alexa_devices", []):
        if not isinstance(device, dict):
            continue
        device_id = str(device.get("tuya_device_id", "")).strip()
        name = str(device.get("name", "")).strip()
        if device_id and name:
            result.setdefault(device_id, []).append(name)
    return result


def switch_datapoints(status: Iterable[Dict[str, Any]]) -> List[Tuple[str, Any]]:
    result: List[Tuple[str, Any]] = []
    for item in status:
        if not isinstance(item, dict):
            continue
        code = str(item.get("code", "")).strip()
        if code == "switch" or code.startswith("switch_"):
            result.append((code, item.get("value")))
    return result


def get_tuya_project_devices(client: TuyaClient) -> List[Dict[str, Any]]:
    """List devices with Tuya's current cloud-project inventory endpoint."""
    devices: List[Dict[str, Any]] = []
    last_id = ""
    for _ in range(20):
        params: Dict[str, Any] = {"page_size": 20}
        if last_id:
            params["last_id"] = last_id
        page = client._request("GET", "/v2.0/cloud/thing/device", params=params)
        if not isinstance(page, list):
            break
        devices.extend(item for item in page if isinstance(item, dict))
        if len(page) < 20:
            break
        next_last_id = str(page[-1].get("id", "")).strip()
        if not next_last_id or next_last_id == last_id:
            break
        last_id = next_last_id
    return devices


def normalize_tuya_device(device: Dict[str, Any]) -> Dict[str, Any]:
    """Normalize fields without retaining sensitive project metadata."""
    custom_name = str(device.get("customName", "")).strip()
    cloud_name = str(device.get("name", "")).strip()
    return {
        "id": str(device.get("id", "")).strip(),
        "name": custom_name or cloud_name,
        "category": str(device.get("category", "")).strip(),
        "online": device.get("online", device.get("isOnline")),
        "status": device.get("status") if isinstance(device.get("status"), list) else [],
    }


def check_tuya(config_dir: Path, wanted: Optional[str], device_ids: List[str]) -> bool:
    print("Tuya")
    print("----")
    try:
        config = load_json(config_dir / "tuya_config.json")
        access_id = str(config.get("access_id", "")).strip()
        access_secret = str(config.get("access_secret", "")).strip()
        if not access_id or not access_secret:
            raise RuntimeError("tuya_config.json is missing access_id or access_secret")
        client = TuyaClient(
            access_id,
            access_secret,
            str(config.get("data_center", "western_america")),
        )
        if device_ids:
            devices = []
            for device_id in device_ids:
                detail = client.get_device_info(device_id)
                if isinstance(detail, dict):
                    devices.append(detail)
        else:
            try:
                devices = get_tuya_project_devices(client)
            except Exception as project_exc:
                print(f"WARNING: current project inventory endpoint failed: {project_exc}")
                print("Trying the legacy user-device inventory endpoint...")
                devices = client.get_devices()
    except Exception as exc:
        print(f"ERROR: Tuya inventory failed: {exc}\n")
        return False

    normalized = [normalize_tuya_device(device) for device in devices if isinstance(device, dict)]
    selected = [device for device in normalized if matches_name(device["name"], wanted)]
    if not selected:
        print(f"No Tuya devices matched {wanted!r}. Available: {len(normalized)}\n")
        return False

    configured = configured_tuya_names(config_dir)
    all_ok = True
    for device in selected:
        device_id = str(device.get("id", "")).strip()
        status = device["status"]
        if device_id and not status:
            try:
                detail = client.get_device_info(device_id)
                status = detail.get("status", detail.get("properties", []))
            except Exception as exc:
                print(f"  WARNING: could not read datapoints for {device['name'] or '?'}: {exc}")
                status = []
        datapoints = switch_datapoints(status)
        names = configured.get(device_id, [])
        print(
            f"  {device['name']}\tid={device_id}\tcategory={device['category']}\t"
            f"online={str(device['online']).lower()}"
        )
        print(f"    switch datapoints: {', '.join(f'{code}={value}' for code, value in datapoints) or '(none found)'}")
        print(f"    configured in MiLumo: {', '.join(names) if names else 'no'}")
        if datapoints:
            print(f'    suggested power mapping: "tuya_switch_code": "{datapoints[0][0]}"')
        else:
            all_ok = False
    print()
    return all_ok


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Read-only discovery of Hue light IDs and Tuya device/datapoint IDs."
    )
    parser.add_argument("--config-dir", type=Path, default=PROJECT_ROOT / "config")
    parser.add_argument("--name", help="Only show device names containing this text")
    parser.add_argument(
        "--tuya-id",
        action="append",
        default=[],
        help="Check a known Tuya device ID directly (repeatable; bypasses inventory listing)",
    )
    parser.add_argument("--timeout", type=float, default=5.0)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--hue-only", action="store_true")
    group.add_argument("--tuya-only", action="store_true")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    logging.basicConfig(level=logging.WARNING)
    results: List[bool] = []
    if not args.tuya_only:
        results.append(check_hue(args.config_dir, args.name, max(0.5, args.timeout)))
    if not args.hue_only:
        results.append(check_tuya(args.config_dir, args.name, args.tuya_id))
    return 0 if results and all(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
