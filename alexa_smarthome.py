"""
Alexa Smart Home directive handling for MiLumoHomeKit.

This module translates Alexa Smart Home directives into Philips Hue actions
using the existing Hue client already present in the project.
"""

from __future__ import annotations

import json
import logging
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union

from hue_client import HueClient
from alexa_event_gateway import AlexaEventGatewayClient

logger = logging.getLogger(__name__)


class AlexaSmartHomeError(Exception):
    """Base error for Alexa Smart Home handling."""


class AlexaSmartHomeBridge:
    """Handle a minimal Alexa Smart Home implementation for Hue lights."""

    ENDPOINT_PREFIX = "hue-light"
    DEVICE_ENDPOINT_PREFIX = "milumo-device"

    def __init__(
        self,
        hue_client: Optional[HueClient],
        alexa_devices: Optional[Sequence[Any]] = None,
        alexa_device_provider: Optional[Callable[[], Sequence[Any]]] = None,
        event_gateway_client: Optional[AlexaEventGatewayClient] = None,
        oauth_server: Optional[Any] = None,
        discovery_status_path: Optional[Union[str, Path]] = None,
    ):
        self.hue_client = hue_client
        self.alexa_devices = list(alexa_devices or [])
        self.alexa_device_provider = alexa_device_provider
        self.event_gateway_client = event_gateway_client
        self.oauth_server = oauth_server
        self.discovery_status_path = (
            Path(discovery_status_path) if discovery_status_path else None
        )
        self._discovery_lock = threading.Lock()
        self._discovery_status: Dict[str, Any] = self._load_discovery_status()

    def handle_directive(self, directive: Dict[str, Any]) -> Tuple[Dict[str, Any], int]:
        """Process a single Alexa Smart Home directive."""
        try:
            header = directive["directive"]["header"]
            namespace = header["namespace"]
            name = header["name"]
        except KeyError as exc:
            logger.error(f"Alexa directive missing required field: {exc}")
            return self._error_response(
                directive,
                error_type="INVALID_DIRECTIVE",
                message="Directive is missing required fields.",
                status_code=400,
            )

        logger.info(f"Alexa Smart Home directive received: {namespace}.{name}")

        if namespace == "Alexa.Authorization" and name == "AcceptGrant":
            return self._accept_grant_response(directive)
        if namespace == "Alexa.Discovery" and name == "Discover":
            return self._discovery_response(directive), 200
        if namespace == "Alexa.PowerController" and name in {"TurnOn", "TurnOff"}:
            return self._power_response(directive, turn_on=(name == "TurnOn"))
        if namespace == "Alexa.ChannelController" and name == "ChangeChannel":
            return self._change_channel_response(directive)
        if namespace == "Alexa.ChannelController" and name == "SkipChannels":
            return self._skip_channels_response(directive)
        if namespace == "Alexa" and name == "ReportState":
            return self._state_report_response(directive)

        return self._error_response(
            directive,
            error_type="INVALID_DIRECTIVE",
            message=f"Unsupported directive: {namespace}.{name}",
            status_code=400,
        )

    def preview_endpoints(self) -> List[Dict[str, Any]]:
        """Return the discovery payload endpoints without Alexa envelope."""
        endpoints: List[Dict[str, Any]] = []
        if self.hue_client:
            try:
                hue_lights = self.hue_client.get_lights()
            except Exception as exc:
                # Unstable Hue must not break Alexa discovery for non-Hue devices.
                logger.error(f"Hue light discovery failed during Alexa endpoint preview: {exc}")
                hue_lights = []
            endpoints.extend(self._build_discovery_endpoint(light) for light in hue_lights)
        endpoints.extend(self._build_device_discovery_endpoint(device) for device in self._current_alexa_devices())
        if self.event_gateway_client:
            # Triggers are intentionally generated from all devices.  This
            # keeps Angel/Samsung/Philips Siri-facing accessories usable while
            # preventing their duplicate MiLumo endpoints from appearing in
            # Alexa alongside the native Tuya endpoints.
            endpoints.extend(self.event_gateway_client.build_trigger_endpoints(self._all_alexa_devices()))
        return endpoints

    def _current_alexa_devices(self) -> Sequence[Any]:
        """Return devices that MiLumo should publish as normal Alexa endpoints.

        ``alexa_exclude`` only suppresses the duplicate normal endpoint.  A
        device may still have an Alexa event/trigger endpoint; those are
        handled separately in ``preview_endpoints``.
        """
        if self.alexa_device_provider:
            try:
                all_devices = list(self.alexa_device_provider())
                return [
                    d for d in all_devices
                    if not getattr(d, "alexa_exclude", False)
                ]
            except Exception as exc:
                logger.error(f"Failed to read Alexa devices from provider: {exc}")
        return [d for d in self.alexa_devices if not getattr(d, "alexa_exclude", False)]

    def _all_alexa_devices(self) -> Sequence[Any]:
        """Return all configured devices for trigger endpoint generation."""
        if self.alexa_device_provider:
            try:
                return list(self.alexa_device_provider())
            except Exception as exc:
                logger.error(f"Failed to read all Alexa devices from provider: {exc}")
        return self.alexa_devices

    def _accept_grant_response(self, directive: Dict[str, Any]) -> Tuple[Dict[str, Any], int]:
        if not self.event_gateway_client or not self.event_gateway_client.is_enabled():
            return self._error_response(
                directive,
                error_type="ACCEPT_GRANT_FAILED",
                message="Alexa event gateway is not configured on this bridge.",
                status_code=500,
            )

        if not self.oauth_server or not self.oauth_server.is_enabled():
            return self._error_response(
                directive,
                error_type="ACCEPT_GRANT_FAILED",
                message="OAuth account linking is not configured on this bridge.",
                status_code=500,
            )

        grantee_token = str(
            directive.get("directive", {}).get("payload", {}).get("grantee", {}).get("token") or ""
        ).strip()
        if not self.oauth_server.validate_access_token(grantee_token):
            return self._error_response(
                directive,
                error_type="INVALID_AUTHORIZATION_CREDENTIAL",
                message="AcceptGrant grantee token is invalid or expired.",
                status_code=403,
            )

        username = self.oauth_server.config.username
        if not self.event_gateway_client.handle_accept_grant(directive, username=username):
            return self._error_response(
                directive,
                error_type="ACCEPT_GRANT_FAILED",
                message="Failed to exchange and store Alexa event-gateway tokens.",
                status_code=500,
            )

        return {
            "event": {
                "header": self._response_header(
                    namespace="Alexa.Authorization",
                    name="AcceptGrant.Response",
                ),
                "payload": {},
            }
        }, 200

    def get_discovery_status(self) -> Dict[str, Any]:
        """Return the last Alexa Discover snapshot (for admin UI / health)."""
        with self._discovery_lock:
            status = dict(self._discovery_status)
        # Always include a fresh would-be payload count so admins can compare
        # “last Discover” with “what we would advertise now”.
        try:
            current = self.preview_endpoints()
            status["current_endpoint_count"] = len(current)
            status["current_endpoints"] = [
                {
                    "friendlyName": endpoint.get("friendlyName"),
                    "displayCategories": endpoint.get("displayCategories") or [],
                }
                for endpoint in current
            ]
        except Exception as exc:
            logger.error("Failed to preview current Alexa endpoints for status: %s", exc)
            status["current_endpoint_count"] = None
            status["current_endpoints"] = []
            status["current_error"] = str(exc)
        return status

    def _empty_discovery_status(self) -> Dict[str, Any]:
        return {
            "last_at": None,
            "endpoint_count": 0,
            "endpoints": [],
            "tv_count": 0,
            "switch_count": 0,
            "light_count": 0,
            "other_count": 0,
            "message": "No Alexa Discover request received yet since tracking started.",
        }

    def _load_discovery_status(self) -> Dict[str, Any]:
        empty = self._empty_discovery_status()
        path = self.discovery_status_path
        if not path or not path.is_file():
            return empty
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict):
                return empty
            empty.update(payload)
            return empty
        except Exception as exc:
            logger.warning("Failed to load Alexa discovery status from %s: %s", path, exc)
            return empty

    def _persist_discovery_status(self, status: Dict[str, Any]) -> None:
        path = self.discovery_status_path
        if not path:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(path.suffix + ".tmp")
            tmp.write_text(json.dumps(status, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            tmp.replace(path)
        except Exception as exc:
            logger.warning("Failed to persist Alexa discovery status to %s: %s", path, exc)

    def _record_discovery(self, endpoints: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Record a successful Discover.Response for the admin panel."""
        summaries: List[Dict[str, Any]] = []
        tv_count = switch_count = light_count = other_count = 0
        for endpoint in endpoints:
            categories = list(endpoint.get("displayCategories") or [])
            category = str(categories[0]).upper() if categories else "OTHER"
            if category == "TV":
                tv_count += 1
            elif category == "SWITCH":
                switch_count += 1
            elif category == "LIGHT":
                light_count += 1
            else:
                other_count += 1
            capabilities = [
                capability.get("interface")
                for capability in (endpoint.get("capabilities") or [])
                if isinstance(capability, dict) and capability.get("interface")
            ]
            summaries.append(
                {
                    "friendlyName": endpoint.get("friendlyName"),
                    "displayCategories": categories,
                    "endpointId": endpoint.get("endpointId"),
                    "capabilities": capabilities,
                }
            )

        status = {
            "last_at": datetime.now(timezone.utc)
            .replace(microsecond=0)
            .isoformat()
            .replace("+00:00", "Z"),
            "endpoint_count": len(endpoints),
            "endpoints": summaries,
            "tv_count": tv_count,
            "switch_count": switch_count,
            "light_count": light_count,
            "other_count": other_count,
            "message": f"Alexa Discover returned {len(endpoints)} endpoint(s).",
        }
        with self._discovery_lock:
            self._discovery_status = status
            self._persist_discovery_status(status)
        logger.info(
            "Alexa Discover recorded: %s endpoint(s) (TV=%s SWITCH=%s LIGHT=%s)",
            len(endpoints),
            tv_count,
            switch_count,
            light_count,
        )
        return status

    def _discovery_response(self, directive: Dict[str, Any]) -> Dict[str, Any]:
        endpoints = self.preview_endpoints()
        self._record_discovery(endpoints)
        return {
            "event": {
                "header": self._response_header(
                    namespace="Alexa.Discovery",
                    name="Discover.Response",
                ),
                "payload": {
                    "endpoints": endpoints,
                },
            }
        }

    def _power_response(self, directive: Dict[str, Any], turn_on: bool) -> Tuple[Dict[str, Any], int]:
        resolved = self._resolve_endpoint(directive)
        if not self._is_resolved_endpoint(resolved):
            # `_error_response` returns (body, status); do not unpack as a 3-tuple.
            return resolved  # type: ignore[return-value]

        kind, identifier, friendly_name = resolved
        success = self._set_endpoint_state(kind, identifier, turn_on)
        if not success:
            return self._error_response(
                directive,
                error_type="ENDPOINT_UNREACHABLE",
                message=f"Unable to change power for '{friendly_name}'.",
                status_code=500,
            )

        properties = [
            self._property(
                namespace="Alexa.PowerController",
                name="powerState",
                value="ON" if turn_on else "OFF",
            ),
            self._property(
                namespace="Alexa.EndpointHealth",
                name="connectivity",
                value={"value": "OK"},
            ),
        ]

        return self._response_with_context(
            directive=directive,
            namespace="Alexa",
            name="Response",
            endpoint_id=self._resolved_endpoint_id(kind, identifier),
            properties=properties,
        ), 200

    def _state_report_response(self, directive: Dict[str, Any]) -> Tuple[Dict[str, Any], int]:
        resolved = self._resolve_endpoint(directive)
        if not self._is_resolved_endpoint(resolved):
            # `_error_response` returns (body, status); do not unpack as a 3-tuple.
            return resolved  # type: ignore[return-value]

        kind, identifier, _friendly_name = resolved
        state = self._get_endpoint_state(kind, identifier)
        if state is None:
            return self._error_response(
                directive,
                error_type="ENDPOINT_UNREACHABLE",
                message=f"Unable to retrieve state for endpoint '{identifier}'.",
                status_code=500,
            )

        properties = [
            self._property(
                namespace="Alexa.PowerController",
                name="powerState",
                value="ON" if state else "OFF",
            ),
            self._property(
                namespace="Alexa.EndpointHealth",
                name="connectivity",
                value={"value": "OK"},
            ),
        ]
        if kind == "device" and self.alexa_device_provider:
            manager = getattr(self.alexa_device_provider, "__self__", None)
            current_channel = getattr(manager, "channel_states", {}).get(identifier) if manager else None
            devices = getattr(manager, "devices", {}) if manager else {}
            if isinstance(devices, dict):
                device = devices.get(identifier)
            else:
                device = next(
                    (candidate for candidate in devices if getattr(candidate, "name", None) == identifier),
                    None,
                )
            if current_channel and device and current_channel in device.channels:
                properties.append(
                    self._property(
                        namespace="Alexa.ChannelController",
                        name="channel",
                        value=self._channel_value(current_channel, device.channels[current_channel]),
                    )
                )

        return self._response_with_context(
            directive=directive,
            namespace="Alexa",
            name="StateReport",
            endpoint_id=self._resolved_endpoint_id(kind, identifier),
            properties=properties,
        ), 200

    def _resolve_endpoint(self, directive: Dict[str, Any]) -> Any:
        endpoint = directive.get("directive", {}).get("endpoint", {})
        endpoint_id = str(endpoint.get("endpointId", "")).strip()
        if not endpoint_id:
            return self._error_response(
                directive,
                error_type="NO_SUCH_ENDPOINT",
                message="Endpoint identifier is required.",
                status_code=404,
            )

        light_id = self._parse_endpoint_id(endpoint_id)
        if light_id and self.hue_client:
            for light in self.hue_client.get_lights():
                if str(light.get("id")) == light_id:
                    return "hue", light_id, str(light.get("name") or light_id)

        device_name = self._parse_device_endpoint_id(endpoint_id)
        if device_name:
            for device in self._current_alexa_devices():
                if getattr(device, "name", None) == device_name:
                    return "device", device_name, device_name

        if not light_id and not device_name:
            return self._error_response(
                directive,
                error_type="NO_SUCH_ENDPOINT",
                message=f"Unsupported endpoint '{endpoint_id}'.",
                status_code=404,
            )

        return self._error_response(
            directive,
            error_type="NO_SUCH_ENDPOINT",
            message=f"Endpoint '{endpoint_id}' was not found.",
            status_code=404,
        )

    def _build_discovery_endpoint(self, light: Dict[str, Any]) -> Dict[str, Any]:
        light_id = str(light.get("id"))
        friendly_name = str(light.get("name") or f"Hue Light {light_id}")
        return {
            "endpointId": self._endpoint_id(light_id),
            "manufacturerName": "MiLumoHomeKit",
            "friendlyName": friendly_name,
            "description": f"Philips Hue light '{friendly_name}' exposed by MiLumoHomeKit",
            "displayCategories": ["LIGHT"],
            "cookie": {
                "bridge": "philips-hue",
                "lightId": light_id,
            },
            "capabilities": [
                {
                    "type": "AlexaInterface",
                    "interface": "Alexa",
                    "version": "3",
                },
                {
                    "type": "AlexaInterface",
                    "interface": "Alexa.PowerController",
                    "version": "3",
                    "properties": {
                        "supported": [{"name": "powerState"}],
                        "proactivelyReported": False,
                        "retrievable": True,
                    },
                },
                {
                    "type": "AlexaInterface",
                    "interface": "Alexa.EndpointHealth",
                    "version": "3",
                    "properties": {
                        "supported": [{"name": "connectivity"}],
                        "proactivelyReported": False,
                        "retrievable": True,
                    },
                },
            ],
        }

    def _build_device_discovery_endpoint(self, device: Any) -> Dict[str, Any]:
        name = str(getattr(device, "name", "")).strip()
        device_type = str(getattr(device, "type", "switch")).lower()
        category = "LIGHT" if device_type in {"light", "lamp", "bulb"} else ("TV" if device_type == "tv" else "SWITCH")
        return {
            "endpointId": self._device_endpoint_id(name),
            "manufacturerName": "MiLumoHomeKit",
            "friendlyName": name,
            "description": f"MiLumo {device_type} '{name}'",
            "displayCategories": [category],
            "cookie": {"bridge": "milumo", "deviceName": name},
            "capabilities": self._power_capabilities(device),
        }

    def _power_capabilities(self, device: Optional[Any] = None) -> List[Dict[str, Any]]:
        capabilities = [
            {"type": "AlexaInterface", "interface": "Alexa", "version": "3"},
            {"type": "AlexaInterface", "interface": "Alexa.PowerController", "version": "3", "properties": {"supported": [{"name": "powerState"}], "proactivelyReported": False, "retrievable": True}},
            {"type": "AlexaInterface", "interface": "Alexa.EndpointHealth", "version": "3", "properties": {"supported": [{"name": "connectivity"}], "proactivelyReported": False, "retrievable": True}},
        ]
        if device is not None and str(getattr(device, "type", "")).lower() == "tv" and getattr(device, "channels", {}):
            capabilities.insert(
                2,
                {
                    "type": "AlexaInterface",
                    "interface": "Alexa.ChannelController",
                    "version": "3",
                    "properties": {
                        "supported": [{"name": "channel"}],
                        "proactivelyReported": False,
                        "retrievable": True,
                    },
                },
            )
        return capabilities

    def _device_manager(self) -> Optional[Any]:
        if not self.alexa_device_provider:
            return None
        return getattr(self.alexa_device_provider, "__self__", None)

    def _channel_value(self, key: str, config: Dict[str, Any]) -> Dict[str, Any]:
        name = str(config.get("name") or key).strip()
        value: Dict[str, Any] = {"callSign": name}
        try:
            float(key)
            value["number"] = key
        except (TypeError, ValueError):
            pass
        return value

    def _channel_candidates(self, directive: Dict[str, Any]) -> List[str]:
        payload = directive.get("directive", {}).get("payload", {})
        channel = payload.get("channel") or {}
        metadata = payload.get("channelMetadata") or {}
        candidates: List[str] = []
        for field in ("number", "callSign", "affiliateCallSign", "uri"):
            value = channel.get(field)
            if value is not None and str(value).strip():
                candidates.append(str(value).strip())
        name = metadata.get("name")
        if name is not None and str(name).strip():
            candidates.append(str(name).strip())
        return candidates

    def _channel_response(
        self,
        directive: Dict[str, Any],
        resolved: Tuple[str, Tuple[str, Dict[str, Any]]],
    ) -> Tuple[Dict[str, Any], int]:
        device_name, (channel_key, config) = resolved
        endpoint_id = self._device_endpoint_id(device_name)
        properties = [
            self._property(
                namespace="Alexa.ChannelController",
                name="channel",
                value=self._channel_value(channel_key, config),
            ),
            self._property(
                namespace="Alexa.EndpointHealth",
                name="connectivity",
                value={"value": "OK"},
            ),
        ]
        return self._response_with_context(
            directive=directive,
            namespace="Alexa",
            name="Response",
            endpoint_id=endpoint_id,
            properties=properties,
        ), 200

    def _change_channel_response(self, directive: Dict[str, Any]) -> Tuple[Dict[str, Any], int]:
        resolved_endpoint = self._resolve_endpoint(directive)
        if not self._is_resolved_endpoint(resolved_endpoint):
            return resolved_endpoint  # type: ignore[return-value]
        if resolved_endpoint[0] != "device":
            return self._error_response(
                directive,
                error_type="INVALID_DIRECTIVE",
                message="Channel control is only supported on MiLumo TV devices.",
                status_code=400,
            )
        _kind, device_name, _friendly_name = resolved_endpoint
        candidates = self._channel_candidates(directive)
        manager = self._device_manager()
        resolved = manager.execute_channel(device_name, candidates) if manager and candidates else None
        if not resolved:
            return self._error_response(
                directive,
                error_type="INVALID_VALUE",
                message=f"Channel not found or unavailable for '{device_name}'.",
                status_code=400,
            )
        return self._channel_response(directive, (device_name, resolved))

    def _skip_channels_response(self, directive: Dict[str, Any]) -> Tuple[Dict[str, Any], int]:
        resolved_endpoint = self._resolve_endpoint(directive)
        if not self._is_resolved_endpoint(resolved_endpoint):
            return resolved_endpoint  # type: ignore[return-value]
        if resolved_endpoint[0] != "device":
            return self._error_response(
                directive,
                error_type="INVALID_DIRECTIVE",
                message="Channel control is only supported on MiLumo TV devices.",
                status_code=400,
            )
        _kind, device_name, _friendly_name = resolved_endpoint
        count = directive.get("directive", {}).get("payload", {}).get("channelCount")
        try:
            step = int(count)
        except (TypeError, ValueError):
            step = 0
        if step not in {-1, 1}:
            return self._error_response(
                directive,
                error_type="INVALID_VALUE",
                message="channelCount must be 1 or -1.",
                status_code=400,
            )
        manager = self._device_manager()
        resolved = manager.execute_channel_step(device_name, step) if manager else None
        if not resolved:
            return self._error_response(
                directive,
                error_type="ENDPOINT_UNREACHABLE",
                message=f"Unable to change channel for '{device_name}'.",
                status_code=500,
            )
        return self._channel_response(directive, (device_name, resolved))

    def _set_endpoint_state(self, kind: str, identifier: str, state: bool) -> bool:
        if kind == "hue" and self.hue_client:
            return self.hue_client.set_light_state(identifier, state)
        if kind == "device" and self.alexa_device_provider:
            # The bound provider is the manager's get_devices method; obtain
            # its owner instead of duplicating a second command path.
            manager = getattr(self.alexa_device_provider, "__self__", None)
            return bool(manager and manager.execute_alexa_command(identifier, "on" if state else "off"))
        return False

    def _get_endpoint_state(self, kind: str, identifier: str) -> Optional[bool]:
        if kind == "hue" and self.hue_client:
            return self.hue_client.get_light_state(identifier)
        if kind == "device" and self.alexa_device_provider:
            manager = getattr(self.alexa_device_provider, "__self__", None)
            return manager.get_device_state(identifier) if manager else None
        return None

    def send_trigger_event(self, device_name: str, command: str) -> bool:
        if not self.event_gateway_client:
            logger.error("Attempted to send Alexa trigger event without event gateway client")
            return False
        return self.event_gateway_client.send_trigger_event(device_name, command)

    def _response_with_context(
        self,
        directive: Dict[str, Any],
        namespace: str,
        name: str,
        endpoint_id: str,
        properties: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        header = directive.get("directive", {}).get("header", {})
        response: Dict[str, Any] = {
            "context": {
                "properties": properties,
            },
            "event": {
                "header": self._response_header(
                    namespace=namespace,
                    name=name,
                    correlation_token=header.get("correlationToken"),
                ),
                "endpoint": {
                    "endpointId": endpoint_id,
                },
                "payload": {},
            },
        }
        return response

    def _error_response(
        self,
        directive: Dict[str, Any],
        error_type: str,
        message: str,
        status_code: int,
    ) -> Tuple[Dict[str, Any], int]:
        request_header = directive.get("directive", {}).get("header", {})
        endpoint = directive.get("directive", {}).get("endpoint")
        response: Dict[str, Any] = {
            "event": {
                "header": self._response_header(
                    namespace="Alexa",
                    name="ErrorResponse",
                    correlation_token=request_header.get("correlationToken"),
                ),
                "payload": {
                    "type": error_type,
                    "message": message,
                },
            }
        }
        if isinstance(endpoint, dict) and endpoint.get("endpointId"):
            response["event"]["endpoint"] = {
                "endpointId": endpoint["endpointId"],
            }
        return response, status_code

    def _response_header(
        self,
        namespace: str,
        name: str,
        correlation_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        header: Dict[str, Any] = {
            "messageId": str(uuid.uuid4()),
            "namespace": namespace,
            "name": name,
            "payloadVersion": "3",
        }
        if correlation_token:
            header["correlationToken"] = correlation_token
        return header

    def _property(self, namespace: str, name: str, value: Any) -> Dict[str, Any]:
        return {
            "namespace": namespace,
            "name": name,
            "value": value,
            "timeOfSample": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
            "uncertaintyInMilliseconds": 500,
        }

    @staticmethod
    def _is_resolved_endpoint(resolved: Any) -> bool:
        """True when `_resolve_endpoint` returned a success 3-tuple.

        Error paths return `_error_response(...)` which is a 2-tuple
        ``(body, status_code)``. Treating every tuple as success caused
        ``ValueError: not enough values to unpack`` and HTTP 500s on
        ReportState for unknown/stale endpoints.
        """
        return isinstance(resolved, tuple) and len(resolved) == 3

    def _endpoint_id(self, light_id: str) -> str:
        return f"{self.ENDPOINT_PREFIX}:{light_id}"

    def _device_endpoint_id(self, name: str) -> str:
        return f"{self.DEVICE_ENDPOINT_PREFIX}:{uuid.uuid5(uuid.NAMESPACE_URL, name)}"

    def _resolved_endpoint_id(self, kind: str, identifier: str) -> str:
        return self._endpoint_id(identifier) if kind == "hue" else self._device_endpoint_id(identifier)

    def _parse_endpoint_id(self, endpoint_id: str) -> Optional[str]:
        prefix = f"{self.ENDPOINT_PREFIX}:"
        if endpoint_id.startswith(prefix):
            return endpoint_id[len(prefix):]
        return None

    def _parse_device_endpoint_id(self, endpoint_id: str) -> Optional[str]:
        for device in self._current_alexa_devices():
            name = str(getattr(device, "name", ""))
            if endpoint_id == self._device_endpoint_id(name):
                return name
        return None
