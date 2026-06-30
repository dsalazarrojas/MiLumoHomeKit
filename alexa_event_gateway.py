"""
Alexa event gateway support for MiLumoHomeKit.

This module handles:
- Exchanging AcceptGrant authorization codes for Alexa event-gateway tokens.
- Refreshing those tokens when needed.
- Sending Alexa.SimpleEventSource events for virtual trigger endpoints.
"""

from __future__ import annotations

import json
import logging
import os
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

import requests

UTC = timezone.utc
logger = logging.getLogger(__name__)


def utc_now() -> datetime:
    return datetime.now(UTC)


def isoformat(dt: datetime) -> str:
    return dt.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_timestamp(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)
    except ValueError:
        return None


class AlexaEventGatewayStorage:
    """File-backed storage for Alexa event-gateway tokens."""

    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def load(self) -> Dict[str, Any]:
        if not self.path.is_file():
            return {"customers": {}}
        with self.path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
        data.setdefault("customers", {})
        return data

    def save(self, data: Dict[str, Any]) -> None:
        temp_path = self.path.with_suffix(".tmp")
        with temp_path.open("w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
        temp_path.replace(self.path)


@dataclass
class AlexaEventGatewayConfig:
    enabled: bool
    client_id: str
    client_secret: str
    region: str
    token_url: str
    gateway_url: str


class AlexaEventGatewayClient:
    """Manage Alexa event-gateway credentials and SimpleEventSource events."""

    COMMAND_INSTANCE_ASSETS = {
        "on": "Alexa.Button.OnButton",
        "off": "Alexa.Button.OffButton",
    }

    COMMAND_TEXT_LABELS = {
        "on": "On button",
        "off": "Off button",
    }

    EVENT_ASSET = "Alexa.Button.SinglePush"
    NAMESPACE = uuid.UUID("0d90c9f7-b45d-4c92-9254-4a770f4ca690")

    REGION_GATEWAYS = {
        "na": "https://api.amazonalexa.com/v3/events",
        "eu": "https://api.eu.amazonalexa.com/v3/events",
        "fe": "https://api.fe.amazonalexa.com/v3/events",
    }

    def __init__(self, config_dir: str | Path = "config"):
        self.config_dir = Path(config_dir)
        self.storage = AlexaEventGatewayStorage(self.config_dir / "alexa_event_tokens.json")
        self.config = self._load_config()
        self.session = requests.Session()
        self.timeout_seconds = 10

    def _load_config(self) -> AlexaEventGatewayConfig:
        client_id = (os.environ.get("MILUMO_ALEXA_EVENT_CLIENT_ID") or "").strip()
        client_secret = (os.environ.get("MILUMO_ALEXA_EVENT_CLIENT_SECRET") or "").strip()
        region = (os.environ.get("MILUMO_ALEXA_EVENT_REGION") or "na").strip().lower()
        if region not in self.REGION_GATEWAYS:
            logger.warning(f"Unsupported MILUMO_ALEXA_EVENT_REGION '{region}', defaulting to 'na'")
            region = "na"

        return AlexaEventGatewayConfig(
            enabled=bool(client_id and client_secret),
            client_id=client_id,
            client_secret=client_secret,
            region=region,
            token_url="https://api.amazon.com/auth/o2/token",
            gateway_url=self.REGION_GATEWAYS[region],
        )

    def is_enabled(self) -> bool:
        return self.config.enabled

    def health_payload(self, trigger_device_count: int = 0) -> Dict[str, Any]:
        token_record = self._get_customer_record()
        expires_at = parse_timestamp(token_record.get("access_token_expires_at")) if token_record else None

        return {
            "enabled": self.config.enabled,
            "client_id_configured": bool(self.config.client_id),
            "client_secret_configured": bool(self.config.client_secret),
            "region": self.config.region,
            "gateway_url": self.config.gateway_url,
            "trigger_device_count": trigger_device_count,
            "token_available": bool(token_record and token_record.get("access_token") and token_record.get("refresh_token")),
            "access_token_expires_at": isoformat(expires_at) if expires_at else None,
        }

    def build_trigger_endpoints(self, devices: Sequence[Any]) -> List[Dict[str, Any]]:
        endpoints: List[Dict[str, Any]] = []
        for device in devices:
            trigger_commands = self._supported_trigger_commands(device)
            if not trigger_commands:
                continue
            capabilities = [
                {
                    "type": "AlexaInterface",
                    "interface": "Alexa",
                    "version": "3",
                }
            ]
            for command in trigger_commands:
                capabilities.append(self._build_simple_event_capability(device.name, command))

            endpoints.append(
                {
                    "endpointId": self.endpoint_id_for_device(device.name),
                    "manufacturerName": "MiLumoHomeKit",
                    "friendlyName": f"{device.name} Trigger",
                    "description": f"Virtual Alexa trigger endpoint for MiLumo device '{device.name}'",
                    "displayCategories": ["REMOTE"],
                    "cookie": {
                        "bridge": "milumo-trigger",
                        "deviceName": device.name,
                    },
                    "capabilities": capabilities,
                }
            )
        return endpoints

    def send_trigger_event(self, device_name: str, command: str) -> bool:
        if not self.config.enabled:
            logger.error("Alexa event gateway is not configured")
            return False

        access_token = self._get_valid_access_token()
        if not access_token:
            logger.error(f"No valid Alexa event-gateway token available for trigger '{device_name}'/{command}")
            return False

        payload = {
            "event": {
                "header": {
                    "namespace": "Alexa.SimpleEventSource",
                    "name": "Event",
                    "instance": self.instance_id_for_device_command(device_name, command),
                    "messageId": str(uuid.uuid4()),
                    "payloadVersion": "1.0",
                },
                "endpoint": {
                    "scope": {
                        "type": "BearerToken",
                        "token": access_token,
                    },
                    "endpointId": self.endpoint_id_for_device(device_name),
                    "cookie": {},
                },
                "payload": {
                    "id": self.event_id_for_device_command(device_name, command),
                    "timestamp": isoformat(utc_now()),
                },
            }
        }

        return self._post_event(payload=payload, access_token=access_token, retry_on_unauthorized=True)

    def handle_accept_grant(self, directive: Dict[str, Any], username: str) -> bool:
        if not self.config.enabled:
            logger.error("Received AcceptGrant but Alexa event gateway is not configured")
            return False

        grant = directive.get("directive", {}).get("payload", {}).get("grant", {})
        auth_code = str(grant.get("code") or "").strip()
        if not auth_code:
            logger.error("AcceptGrant directive missing authorization code")
            return False

        data = {
            "grant_type": "authorization_code",
            "code": auth_code,
            "client_id": self.config.client_id,
            "client_secret": self.config.client_secret,
        }

        try:
            response = self.session.post(
                self.config.token_url,
                data=data,
                headers={"Content-Type": "application/x-www-form-urlencoded;charset=UTF-8"},
                timeout=self.timeout_seconds,
            )
            response.raise_for_status()
            token_payload = response.json()
        except Exception as exc:
            logger.error(f"Failed to exchange Alexa AcceptGrant code for event token: {exc}")
            return False

        self._store_token_payload(username=username, token_payload=token_payload)
        logger.info("Stored Alexa event-gateway tokens successfully")
        return True

    def endpoint_id_for_device(self, device_name: str) -> str:
        return f"milumo-trigger-{uuid.uuid5(self.NAMESPACE, device_name)}"

    def instance_id_for_device_command(self, device_name: str, command: str) -> str:
        return str(uuid.uuid5(self.NAMESPACE, f"{device_name}:{command}:instance"))

    def event_id_for_device_command(self, device_name: str, command: str) -> str:
        return f"event-{uuid.uuid5(self.NAMESPACE, f'{device_name}:{command}:event')}"

    def _build_simple_event_capability(self, device_name: str, command: str) -> Dict[str, Any]:
        instance_labels = self._instance_labels_for_command(command)
        return {
            "type": "AlexaInterface",
            "interface": "Alexa.SimpleEventSource",
            "instance": self.instance_id_for_device_command(device_name, command),
            "version": "1.0",
            "capabilityResources": {
                "friendlyNames": instance_labels,
            },
            "configuration": {
                "supportedEvents": [
                    {
                        "id": self.event_id_for_device_command(device_name, command),
                        "friendlyNames": [
                            {
                                "@type": "asset",
                                "value": {
                                    "assetId": self.EVENT_ASSET,
                                },
                            }
                        ],
                    }
                ]
            },
        }

    def _instance_labels_for_command(self, command: str) -> List[Dict[str, Any]]:
        asset_id = self.COMMAND_INSTANCE_ASSETS.get(command)
        if asset_id:
            return [
                {
                    "@type": "asset",
                    "value": {
                        "assetId": asset_id,
                    },
                }
            ]
        return [
            {
                "@type": "text",
                "value": {
                    "text": self.COMMAND_TEXT_LABELS.get(command, command.replace("_", " ").title()),
                    "locale": "en-US",
                },
            }
        ]

    def _supported_trigger_commands(self, device: Any) -> List[str]:
        commands: List[str] = []
        for command in getattr(device, "commands", {}).keys():
            is_trigger = getattr(device, "is_trigger_command", None)
            if callable(is_trigger) and is_trigger(command):
                commands.append(command)
        return commands

    def _post_event(self, payload: Dict[str, Any], access_token: str, retry_on_unauthorized: bool) -> bool:
        headers = {
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
        }
        try:
            response = self.session.post(
                self.config.gateway_url,
                json=payload,
                headers=headers,
                timeout=self.timeout_seconds,
            )
        except Exception as exc:
            logger.error(f"Failed to send Alexa event to gateway: {exc}")
            return False

        if 200 <= response.status_code < 300:
            logger.info(f"Alexa event gateway accepted the SimpleEvent (HTTP {response.status_code})")
            return True

        if response.status_code == 401 and retry_on_unauthorized:
            logger.warning("Alexa event gateway rejected token, attempting refresh")
            refreshed_token = self._refresh_access_token()
            if refreshed_token:
                payload["event"]["endpoint"]["scope"]["token"] = refreshed_token
                return self._post_event(payload=payload, access_token=refreshed_token, retry_on_unauthorized=False)

        logger.error(
            f"Alexa event gateway request failed with HTTP {response.status_code}: {response.text[:300]}"
        )
        return False

    def _get_valid_access_token(self) -> Optional[str]:
        token_record = self._get_customer_record()
        if not token_record:
            return None

        expires_at = parse_timestamp(token_record.get("access_token_expires_at"))
        if token_record.get("access_token") and expires_at and expires_at > utc_now() + timedelta(seconds=30):
            return str(token_record["access_token"])

        return self._refresh_access_token()

    def _refresh_access_token(self) -> Optional[str]:
        token_record = self._get_customer_record()
        if not token_record or not token_record.get("refresh_token"):
            logger.error("No Alexa refresh token available")
            return None

        data = {
            "grant_type": "refresh_token",
            "refresh_token": token_record["refresh_token"],
            "client_id": self.config.client_id,
            "client_secret": self.config.client_secret,
        }

        try:
            response = self.session.post(
                self.config.token_url,
                data=data,
                headers={"Content-Type": "application/x-www-form-urlencoded;charset=UTF-8"},
                timeout=self.timeout_seconds,
            )
            response.raise_for_status()
            token_payload = response.json()
        except Exception as exc:
            logger.error(f"Failed to refresh Alexa event-gateway token: {exc}")
            return None

        username = str(token_record.get("username") or "default")
        self._store_token_payload(username=username, token_payload=token_payload, keep_existing_refresh=True)
        refreshed = self._get_customer_record()
        return str(refreshed["access_token"]) if refreshed and refreshed.get("access_token") else None

    def _store_token_payload(
        self,
        username: str,
        token_payload: Dict[str, Any],
        keep_existing_refresh: bool = False,
    ) -> None:
        now = utc_now()
        expires_in = int(token_payload.get("expires_in") or 3600)

        data = self.storage.load()
        customer_record = data["customers"].get(username, {"username": username})
        refresh_token = token_payload.get("refresh_token")
        if keep_existing_refresh and not refresh_token:
            refresh_token = customer_record.get("refresh_token")

        customer_record.update(
            {
                "username": username,
                "access_token": token_payload.get("access_token"),
                "refresh_token": refresh_token,
                "token_type": token_payload.get("token_type", "bearer"),
                "scope": token_payload.get("scope", ""),
                "access_token_expires_at": isoformat(now + timedelta(seconds=expires_in)),
                "updated_at": isoformat(now),
                "region": self.config.region,
                "gateway_url": self.config.gateway_url,
            }
        )
        data["customers"][username] = customer_record
        self.storage.save(data)

    def _get_customer_record(self) -> Optional[Dict[str, Any]]:
        data = self.storage.load()
        customers = data.get("customers", {})
        if not customers:
            return None
        # Single-user deployment: keep the most recent customer record.
        return max(
            customers.values(),
            key=lambda item: item.get("updated_at", ""),
        )
