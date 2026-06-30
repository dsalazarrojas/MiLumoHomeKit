"""
Alexa Smart Home directive handling for MiLumoHomeKit.

This module translates Alexa Smart Home directives into Philips Hue actions
using the existing Hue client already present in the project.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from hue_client import HueClient
from alexa_event_gateway import AlexaEventGatewayClient

logger = logging.getLogger(__name__)


class AlexaSmartHomeError(Exception):
    """Base error for Alexa Smart Home handling."""


class AlexaSmartHomeBridge:
    """Handle a minimal Alexa Smart Home implementation for Hue lights."""

    ENDPOINT_PREFIX = "hue-light"

    def __init__(
        self,
        hue_client: Optional[HueClient],
        alexa_devices: Optional[Sequence[Any]] = None,
        alexa_device_provider: Optional[Callable[[], Sequence[Any]]] = None,
        event_gateway_client: Optional[AlexaEventGatewayClient] = None,
        oauth_server: Optional[Any] = None,
    ):
        self.hue_client = hue_client
        self.alexa_devices = list(alexa_devices or [])
        self.alexa_device_provider = alexa_device_provider
        self.event_gateway_client = event_gateway_client
        self.oauth_server = oauth_server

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
            endpoints.extend(self._build_discovery_endpoint(light) for light in self.hue_client.get_lights())
        if self.event_gateway_client:
            endpoints.extend(self.event_gateway_client.build_trigger_endpoints(self._current_alexa_devices()))
        return endpoints

    def _current_alexa_devices(self) -> Sequence[Any]:
        if self.alexa_device_provider:
            try:
                return list(self.alexa_device_provider())
            except Exception as exc:
                logger.error(f"Failed to read Alexa devices from provider: {exc}")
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

    def _discovery_response(self, directive: Dict[str, Any]) -> Dict[str, Any]:
        endpoints = self.preview_endpoints()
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
        if isinstance(resolved, tuple):
            light_id, friendly_name = resolved
        else:
            return resolved

        success = self.hue_client.set_light_state(light_id, turn_on)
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
            endpoint_id=self._endpoint_id(light_id),
            properties=properties,
        ), 200

    def _state_report_response(self, directive: Dict[str, Any]) -> Tuple[Dict[str, Any], int]:
        resolved = self._resolve_endpoint(directive)
        if isinstance(resolved, tuple):
            light_id, _friendly_name = resolved
        else:
            return resolved

        state = self.hue_client.get_light_state(light_id)
        if state is None:
            return self._error_response(
                directive,
                error_type="ENDPOINT_UNREACHABLE",
                message=f"Unable to retrieve state for endpoint '{light_id}'.",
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

        return self._response_with_context(
            directive=directive,
            namespace="Alexa",
            name="StateReport",
            endpoint_id=self._endpoint_id(light_id),
            properties=properties,
        ), 200

    def _resolve_endpoint(self, directive: Dict[str, Any]) -> Any:
        if not self.hue_client:
            return self._error_response(
                directive,
                error_type="BRIDGE_UNREACHABLE",
                message="Hue bridge is not available.",
                status_code=503,
            )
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
        if not light_id:
            return self._error_response(
                directive,
                error_type="NO_SUCH_ENDPOINT",
                message=f"Unsupported endpoint '{endpoint_id}'.",
                status_code=404,
            )

        for light in self.hue_client.get_lights():
            if str(light.get("id")) == light_id:
                return light_id, str(light.get("name") or light_id)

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

    def _endpoint_id(self, light_id: str) -> str:
        return f"{self.ENDPOINT_PREFIX}:{light_id}"

    def _parse_endpoint_id(self, endpoint_id: str) -> Optional[str]:
        prefix = f"{self.ENDPOINT_PREFIX}:"
        if endpoint_id.startswith(prefix):
            return endpoint_id[len(prefix):]
        return None
