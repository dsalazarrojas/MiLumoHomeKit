"""
REST API Server for MiLumoHomeKit
Provides HTTP endpoints for managing Alexa devices and MP3 files.
"""

import logging
import os
import threading
import json
import subprocess
import shutil
from typing import Optional, Dict, Any, TYPE_CHECKING
from pathlib import Path

from flask import Flask, request, jsonify, send_file, redirect
from werkzeug.utils import secure_filename
from werkzeug.exceptions import BadRequest, NotFound, InternalServerError

try:
    from alexa_smarthome import AlexaSmartHomeBridge
except ImportError:  # pragma: no cover - Alexa Smart Home is optional at import time
    AlexaSmartHomeBridge = None  # type: ignore

try:
    from alexa_event_gateway import AlexaEventGatewayClient
except ImportError:  # pragma: no cover - Alexa event gateway support is optional at import time
    AlexaEventGatewayClient = None  # type: ignore

try:
    from oauth_server import OAuthServer, extract_access_token_from_directive
except ImportError:  # pragma: no cover - OAuth support is optional at import time
    OAuthServer = None  # type: ignore
    extract_access_token_from_directive = None  # type: ignore

try:
    from hue_client import HueClient, HueClientError, HueAPIError
except ImportError:  # pragma: no cover - Hue optional at import time
    HueClient = None  # type: ignore

    class HueClientError(Exception):
        """Fallback Hue client error when hue_client is unavailable."""

    class HueAPIError(HueClientError):
        """Fallback Hue API error when hue_client is unavailable."""

if TYPE_CHECKING:  # pragma: no cover - for type checkers only
    from alexa_device_manager import AlexaDeviceManager

logger = logging.getLogger(__name__)

class RestAPIServer:
    """REST API server for device and file management."""
    
    def __init__(
        self,
        alexa_device_manager: Optional['AlexaDeviceManager'] = None,
        hue_client: Optional[HueClient] = None,
        port: int = 8080,
        host: str = '127.0.0.1',
        service_name: Optional[str] = None,
        restart_timeout: int = 30,
        use_sudo_for_restart: bool = True
    ):
        """
        Initialize the REST API server.
        
        Args:
            alexa_device_manager: AlexaDeviceManager instance
            hue_client: HueClient instance
            port: Server port
            host: Server host
            service_name: Optional systemd service name to manage (defaults to milumohomekit)
            restart_timeout: Seconds to wait for restart command
            use_sudo_for_restart: Whether to prefix restart command with sudo
        """
        self.alexa_device_manager = alexa_device_manager
        self.hue_client = hue_client
        self.hue_lock = threading.Lock()
        self.port = port
        self.host = host
        self.app = Flask(__name__)
        self.server_thread = None
        self.running = False
        self.use_sudo_for_restart = use_sudo_for_restart
        self.restart_timeout = restart_timeout
        self.service_name = self._resolve_service_name(service_name)
        self.service_unit_name = self._normalize_service_name(self.service_name)
        self.systemctl_available = shutil.which('systemctl') is not None
        self.project_root = Path(__file__).resolve().parent
        self.frontend_dir = self._resolve_frontend_dir()
        self.oauth_server = OAuthServer.from_environment(self.project_root / 'config') if OAuthServer is not None else None
        self.alexa_event_gateway = AlexaEventGatewayClient(self.project_root / 'config') if AlexaEventGatewayClient is not None else None
        self.alexa_smarthome_bridge = (
            AlexaSmartHomeBridge(
                self.hue_client,
                alexa_devices=self.alexa_device_manager.get_devices() if self.alexa_device_manager else [],
                alexa_device_provider=self.alexa_device_manager.get_devices if self.alexa_device_manager else None,
                event_gateway_client=self.alexa_event_gateway,
                oauth_server=self.oauth_server,
            )
            if AlexaSmartHomeBridge is not None
            else None
        )

        if self.oauth_server and self.oauth_server.get_session_secret():
            self.app.secret_key = self.oauth_server.get_session_secret()

        if self.frontend_dir:
            logger.info(f"Web UI assets found at: {self.frontend_dir}")
        else:
            logger.info("No web UI assets located; root endpoint will return API info only")
        
        # Configure Flask
        self.app.config['MAX_CONTENT_LENGTH'] = 50 * 1024 * 1024  # 50MB max file size
        
        # Setup routes
        self._setup_routes()
        self._setup_additional_routes()

        if self.alexa_device_manager and self.hue_client:
            try:
                self.alexa_device_manager.register_group_member_handler('hue', self._execute_hue_group_member)
            except Exception as exc:
                logger.error(f"Failed to register Hue group handler: {exc}")
        if self.alexa_device_manager and self.alexa_smarthome_bridge:
            try:
                self.alexa_device_manager.register_trigger_command_handler(self._execute_alexa_trigger_command)
            except Exception as exc:
                logger.error(f"Failed to register Alexa trigger command handler: {exc}")
        
        logger.info(f"REST API server initialized on {host}:{port}")
    
    def _setup_routes(self):
        """Setup all API routes."""

        @self.app.route('/', methods=['GET'])
        def root():
            """Serve the lightweight web UI or API metadata."""
            if self.frontend_dir:
                index_path = self.frontend_dir / 'index.html'
                if index_path.is_file():
                    try:
                        response = send_file(str(index_path))
                        response.headers['Cache-Control'] = 'no-store'
                        return response
                    except Exception as exc:
                        logger.error(f"Error serving web UI index: {exc}")
                        return jsonify({
                            'success': False,
                            'error': 'Failed to serve web UI',
                            'details': str(exc)
                        }), 500
                logger.warning(f"Web UI directory configured but index.html not found at {index_path}")
                return jsonify({
                    'success': False,
                    'error': 'Web UI assets missing',
                    'details': str(index_path)
                }), 503

            endpoints = [
                '/health',
                '/status'
            ]
            
            if self.alexa_device_manager:
                endpoints.extend([
                    '/alexa-devices',
                    '/alexa-devices/<device>/command',
                    '/mp3-files',
                    '/upload-mp3'
                ])

            if self.hue_client:
                endpoints.extend([
                    '/hue-lights',
                    '/hue-lights/<light_id>',
                    '/hue-lights/<light_id>/state'
                ])

            if self.alexa_smarthome_bridge:
                endpoints.extend([
                    '/alexa/smarthome',
                    '/alexa/smarthome/health'
                ])

            if self.oauth_server:
                endpoints.extend([
                    '/oauth/authorize',
                    '/oauth/token',
                    '/oauth/login',
                    '/oauth/health'
                ])

            return jsonify({
                'success': True,
                'message': 'MiLumoHomeKit REST API is running',
                'version': '2.0.0',
                'endpoints': endpoints
            })

        @self.app.route('/oauth/health', methods=['GET'])
        def oauth_health():
            """Show whether OAuth account linking is configured."""
            if not self.oauth_server:
                return jsonify({
                    'success': False,
                    'enabled': False,
                    'error': 'OAuth server is not available'
                }), 503
            return jsonify({
                'success': True,
                'oauth': self.oauth_server.health_payload()
            })

        @self.app.route('/oauth/login', methods=['GET'])
        def oauth_login_form():
            """Render the account-linking login page."""
            if not self.oauth_server or not self.oauth_server.is_enabled():
                return jsonify({
                    'success': False,
                    'error': 'OAuth account linking is not configured'
                }), 503
            next_url = request.args.get('next', '/')
            return self.oauth_server.render_login(next_url=next_url)

        @self.app.route('/oauth/login', methods=['POST'])
        def oauth_login_submit():
            """Handle login submission for account linking."""
            if not self.oauth_server or not self.oauth_server.is_enabled():
                return jsonify({
                    'success': False,
                    'error': 'OAuth account linking is not configured'
                }), 503

            username = str(request.form.get('username', '')).strip()
            password = str(request.form.get('password', ''))
            next_url = str(request.form.get('next', '/oauth/authorize')).strip() or '/oauth/authorize'

            if self.oauth_server.authenticate_login(username=username, password=password):
                self.oauth_server.start_login_session(username)
                return redirect(next_url)

            return self.oauth_server.render_login(next_url=next_url, error='Invalid username or password'), 401

        @self.app.route('/oauth/authorize', methods=['GET'])
        def oauth_authorize():
            """OAuth authorization endpoint for Alexa account linking."""
            if not self.oauth_server:
                return jsonify({
                    'success': False,
                    'error': 'OAuth server is not available'
                }), 503
            return self.oauth_server.authorize(request)

        @self.app.route('/oauth/token', methods=['POST'])
        def oauth_token():
            """OAuth token endpoint for Alexa account linking."""
            if not self.oauth_server:
                return jsonify({
                    'success': False,
                    'error': 'OAuth server is not available'
                }), 503

            form = request.form.to_dict(flat=True)
            # Alexa sends client_id in the form body but client_secret only via
            # HTTP Basic auth header — supplement missing fields from the header.
            auth = request.authorization
            if auth:
                if not form.get("client_id"):
                    form["client_id"] = auth.username or ""
                if not form.get("client_secret"):
                    form["client_secret"] = auth.password or ""
            token_response, status_code = self.oauth_server.token(form)
            return jsonify(token_response), status_code

        @self.app.route('/alexa/smarthome/health', methods=['GET'])
        def alexa_smarthome_health():
            """Expose readiness information for the Alexa Smart Home endpoint."""
            if not self.alexa_smarthome_bridge:
                return jsonify({
                    'success': False,
                    'enabled': False,
                    'error': 'Alexa Smart Home bridge is not available'
                }), 503

            try:
                endpoints = self.alexa_smarthome_bridge.preview_endpoints()
                return jsonify({
                    'success': True,
                    'enabled': True,
                    'endpoint_count': len(endpoints),
                    'endpoints': endpoints,
                    'event_gateway': self.alexa_event_gateway.health_payload(
                        trigger_device_count=len(
                            self.alexa_event_gateway.build_trigger_endpoints(
                                self.alexa_device_manager.get_devices() if self.alexa_device_manager else []
                            )
                        )
                    ) if self.alexa_event_gateway else None
                })
            except Exception as exc:
                logger.error(f"Error generating Alexa Smart Home health payload: {exc}")
                return jsonify({
                    'success': False,
                    'enabled': True,
                    'error': str(exc)
                }), 500

        @self.app.route('/alexa/smarthome', methods=['POST'])
        @self.app.route('/alexa', methods=['POST'])
        def alexa_smarthome_directive():
            """Handle Alexa Smart Home directives for Hue lights."""
            if not self.alexa_smarthome_bridge:
                logger.warning("Alexa Smart Home request received but Hue bridge is unavailable")
                return jsonify({
                    'event': {
                        'header': {
                            'namespace': 'Alexa',
                            'name': 'ErrorResponse',
                            'payloadVersion': '3',
                            'messageId': 'unavailable'
                        },
                        'payload': {
                            'type': 'BRIDGE_UNREACHABLE',
                            'message': 'Hue bridge is not available on this server.'
                        }
                    }
                }), 503

            data = request.get_json(silent=True)
            if not data:
                return jsonify({
                    'event': {
                        'header': {
                            'namespace': 'Alexa',
                            'name': 'ErrorResponse',
                            'payloadVersion': '3',
                            'messageId': 'invalid-json'
                        },
                        'payload': {
                            'type': 'INVALID_DIRECTIVE',
                            'message': 'JSON body is required.'
                        }
                    }
                }), 400

            if self.oauth_server and self.oauth_server.is_enabled():
                directive_header = data.get('directive', {}).get('header', {})
                namespace = directive_header.get('namespace')
                name = directive_header.get('name')

                # AcceptGrant is part of the account-linking handshake and does not
                # use the end-user bearer token sent on discovery/control directives.
                skip_token_validation = namespace == 'Alexa.Authorization' and name == 'AcceptGrant'
                access_token = extract_access_token_from_directive(data) if extract_access_token_from_directive else None
                if not skip_token_validation and not self.oauth_server.validate_access_token(access_token):
                    return jsonify({
                        'event': {
                            'header': {
                                'namespace': 'Alexa',
                                'name': 'ErrorResponse',
                                'payloadVersion': '3',
                                'messageId': 'invalid-token'
                            },
                            'payload': {
                                'type': 'INVALID_AUTHORIZATION_CREDENTIAL',
                                'message': 'Alexa access token is missing, invalid, or expired.'
                            }
                        }
                    }), 403

            try:
                response_body, status_code = self.alexa_smarthome_bridge.handle_directive(data)
                return jsonify(response_body), status_code
            except Exception as exc:
                logger.error(f"Unhandled Alexa Smart Home error: {exc}")
                return jsonify({
                    'event': {
                        'header': {
                            'namespace': 'Alexa',
                            'name': 'ErrorResponse',
                            'payloadVersion': '3',
                            'messageId': 'internal-error'
                        },
                        'payload': {
                            'type': 'INTERNAL_ERROR',
                            'message': str(exc)
                        }
                    }
                }), 500
        
        # Health check
        @self.app.route('/health', methods=['GET'])
        def health_check():
            """Health check endpoint."""
            service_health = self._get_bridge_service_health()
            overall_status = 'healthy'
            if service_health.get('available') and service_health.get('active_state') not in {'active', 'activating'}:
                overall_status = 'degraded'
            return jsonify({
                'status': overall_status,
                'service': 'MiLumoHomeKit REST API',
                'version': '2.0.0',
                'bridge_service': service_health
            })
        
        # Device management endpoints
        @self.app.route('/alexa-devices', methods=['GET'])
        def get_alexa_devices():
            """Get all Alexa devices."""
            if not self.alexa_device_manager:
                logger.warning("Alexa devices requested but manager is not configured")
                return jsonify({
                    'success': False,
                    'error': 'Alexa device manager is not available on this server'
                }), 503
            try:
                devices = self.alexa_device_manager.get_devices()
                device_list = [device.to_dict() for device in devices]
                
                return jsonify({
                    'success': True,
                    'devices': device_list,
                    'count': len(device_list)
                })
                
            except Exception as e:
                logger.error(f"Error getting devices: {e}")
                return jsonify({
                    'success': False,
                    'error': str(e)
                }), 500
        
        @self.app.route('/alexa-devices', methods=['POST'])
        def add_alexa_device():
            """Add a new Alexa device."""
            if not self.alexa_device_manager:
                logger.warning("Attempt to add Alexa device while manager is unavailable")
                return jsonify({
                    'success': False,
                    'error': 'Alexa device manager is not available on this server'
                }), 503
            try:
                data = request.get_json()
                if not data:
                    raise BadRequest("JSON data required")
                
                # Validate required fields
                required_fields = ['name', 'type']
                for field in required_fields:
                    if field not in data:
                        raise BadRequest(f"Missing required field: {field}")
                
                device_type = str(data.get('type', '')).strip().lower()
                if device_type != 'group' and 'commands' not in data:
                    raise BadRequest("Missing required field: commands")
                
                # Add device
                success = self.alexa_device_manager.add_device(
                    name=data['name'],
                    device_type=data['type'],
                    commands=data.get('commands'),
                    members=data.get('members')
                )
                
                if success:
                    return jsonify({
                        'success': True,
                        'message': f"Device '{data['name']}' added successfully"
                    }), 201
                else:
                    return jsonify({
                        'success': False,
                        'error': f"Failed to add device '{data['name']}'"
                    }), 400
                    
            except BadRequest as e:
                return jsonify({
                    'success': False,
                    'error': str(e)
                }), 400
            except Exception as e:
                logger.error(f"Error adding device: {e}")
                return jsonify({
                    'success': False,
                    'error': str(e)
                }), 500
        
        @self.app.route('/alexa-devices/<device_name>', methods=['PUT'])
        def update_alexa_device(device_name):
            """Update an existing Alexa device."""
            if not self.alexa_device_manager:
                logger.warning("Attempt to update Alexa device while manager is unavailable")
                return jsonify({
                    'success': False,
                    'error': 'Alexa device manager is not available on this server'
                }), 503
            try:
                data = request.get_json()
                if not data:
                    raise BadRequest("JSON data required")
                
                # Update device
                success = self.alexa_device_manager.update_device(
                    name=device_name,
                    device_type=data.get('type'),
                    commands=data.get('commands'),
                    members=data.get('members')
                )
                
                if success:
                    return jsonify({
                        'success': True,
                        'message': f"Device '{device_name}' updated successfully"
                    })
                else:
                    return jsonify({
                        'success': False,
                        'error': f"Device '{device_name}' not found or update failed"
                    }), 404
                    
            except BadRequest as e:
                return jsonify({
                    'success': False,
                    'error': str(e)
                }), 400
            except Exception as e:
                logger.error(f"Error updating device: {e}")
                return jsonify({
                    'success': False,
                    'error': str(e)
                }), 500
        
        @self.app.route('/alexa-devices/<device_name>', methods=['DELETE'])
        def delete_alexa_device(device_name):
            """Delete an Alexa device."""
            if not self.alexa_device_manager:
                logger.warning("Attempt to delete Alexa device while manager is unavailable")
                return jsonify({
                    'success': False,
                    'error': 'Alexa device manager is not available on this server'
                }), 503
            try:
                success = self.alexa_device_manager.remove_device(device_name)
                
                if success:
                    return jsonify({
                        'success': True,
                        'message': f"Device '{device_name}' deleted successfully"
                    })
                else:
                    return jsonify({
                        'success': False,
                        'error': f"Device '{device_name}' not found"
                    }), 404
                    
            except Exception as e:
                logger.error(f"Error deleting device: {e}")
                return jsonify({
                    'success': False,
                    'error': str(e)
                }), 500
        
        @self.app.route('/alexa-devices/<device_name>/command', methods=['POST'])
        def execute_device_command(device_name):
            """Execute a command for an Alexa device."""
            if not self.alexa_device_manager:
                logger.warning("Attempt to execute Alexa command while manager is unavailable")
                return jsonify({
                    'success': False,
                    'error': 'Alexa device manager is not available on this server'
                }), 503
            try:
                data = request.get_json()
                logger.info(f"📨 REST API: Received command request for device '{device_name}' with data: {data}")
                
                if not data or 'command' not in data:
                    logger.error(f"❌ REST API: Invalid request data for device '{device_name}': {data}")
                    raise BadRequest("JSON data with 'command' field required")
                
                command = data['command']
                logger.info(f"🎯 REST API: Executing command '{command}' for device '{device_name}'")
                success = self.alexa_device_manager.execute_alexa_command(device_name, command)
                
                if success:
                    logger.info(f"✅ REST API: Command '{command}' executed successfully for device '{device_name}'")
                    return jsonify({
                        'success': True,
                        'message': f"Command '{command}' executed for device '{device_name}'"
                    })
                else:
                    logger.error(f"❌ REST API: Failed to execute command '{command}' for device '{device_name}'")
                    return jsonify({
                        'success': False,
                        'error': f"Failed to execute command '{command}' for device '{device_name}'"
                    }), 400
                    
            except BadRequest as e:
                return jsonify({
                    'success': False,
                    'error': str(e)
                }), 400
            except Exception as e:
                logger.error(f"Error executing command: {e}")
                return jsonify({
                    'success': False,
                    'error': str(e)
                }), 500

        @self.app.route('/hue-lights', methods=['GET'])
        def get_hue_lights():
            """Get all Hue lights."""
            if not self.hue_client:
                logger.warning("Hue lights requested but Hue client is not configured")
                return jsonify({
                    'success': False,
                    'error': 'Hue support is not configured on this server'
                }), 503

            try:
                with self.hue_lock:
                    lights = self.hue_client.get_lights()
                serialized = [self._serialize_hue_light(light) for light in lights]
                return jsonify({
                    'success': True,
                    'lights': serialized,
                    'count': len(serialized)
                })
            except Exception as exc:
                logger.error(f"Error retrieving Hue lights: {exc}")
                return jsonify({
                    'success': False,
                    'error': f"Failed to retrieve Hue lights: {exc}"
                }), 500

        @self.app.route('/hue-lights/<light_id>', methods=['GET'])
        def get_hue_light(light_id: str):
            """Get a single Hue light."""
            if not self.hue_client:
                logger.warning("Hue light requested but Hue client is not configured")
                return jsonify({
                    'success': False,
                    'error': 'Hue support is not configured on this server'
                }), 503

            try:
                with self.hue_lock:
                    lights = self.hue_client.get_lights()
                for light in lights:
                    if light.get('id') == light_id:
                        return jsonify({
                            'success': True,
                            'light': self._serialize_hue_light(light)
                        })
                raise NotFound(f"Hue light '{light_id}' not found")
            except NotFound as exc:
                return jsonify({
                    'success': False,
                    'error': str(exc)
                }), 404
            except Exception as exc:
                logger.error(f"Error retrieving Hue light '{light_id}': {exc}")
                return jsonify({
                    'success': False,
                    'error': f"Failed to retrieve Hue light '{light_id}': {exc}"
                }), 500

        @self.app.route('/hue-lights/<light_id>/state', methods=['POST'])
        def set_hue_light_state(light_id: str):
            """Set the on/off state for a Hue light."""
            if not self.hue_client:
                logger.warning("Hue state change requested but Hue client is not configured")
                return jsonify({
                    'success': False,
                    'error': 'Hue support is not configured on this server'
                }), 503

            data = request.get_json(silent=True) or {}

            desired_state: Optional[bool] = None
            if 'on' in data:
                if isinstance(data['on'], bool):
                    desired_state = data['on']
                else:
                    return jsonify({
                        'success': False,
                        'error': "'on' field must be a boolean"
                    }), 400
            elif 'command' in data:
                command = str(data['command']).strip().lower()
                if command in {'on', 'off'}:
                    desired_state = (command == 'on')
                else:
                    return jsonify({
                        'success': False,
                        'error': "Invalid command. Use 'on' or 'off'."
                    }), 400
            else:
                return jsonify({
                    'success': False,
                    'error': "Request must include 'on' boolean or 'command' string"
                }), 400

            if desired_state is None:
                return jsonify({
                    'success': False,
                    'error': 'Unable to determine desired state'
                }), 400

            try:
                if self._set_hue_light_state(light_id, desired_state):
                    return jsonify({
                        'success': True,
                        'light': light_id,
                        'is_on': desired_state
                    })
                else:
                    return jsonify({
                        'success': False,
                        'error': f"Failed to set Hue light '{light_id}' state"
                    }), 500
            except Exception as exc:
                logger.error(f"Error setting Hue light '{light_id}' state: {exc}")
                return jsonify({
                    'success': False,
                    'error': f"Failed to set Hue light '{light_id}' state: {exc}"
                }), 500

    def _execute_hue_group_member(self, command: str, member: Any) -> bool:
        """Handle Hue group member execution for group commands."""
        if not self.hue_client:
            logger.error("Hue group handler invoked but hue_client is not available")
            return False

        if not command:
            logger.error("Hue group handler received empty command")
            return False

        normalized_command = command.strip().lower()
        if normalized_command not in ('on', 'off'):
            logger.warning(f"Hue group handler received unsupported command '{command}'")
            return False

        member_id = getattr(member, 'id', None) or getattr(member, 'name', None) or ''
        if not member_id:
            if isinstance(member, dict):
                member_id = member.get('id') or member.get('name') or ''
        member_id = str(member_id).strip()
        if not member_id:
            logger.error("Hue group handler received member without identifier")
            return False

        target_state = normalized_command == 'on'
        return self._set_hue_light_state(member_id, target_state)

    def _set_hue_light_state(self, identifier: str, target_state: bool) -> bool:
        """Set Hue light state by id or name with fallback resolution."""
        if not self.hue_client:
            return False

        with self.hue_lock:
            logger.info(f"Hue group handler: setting '{identifier}' to {target_state}")
            try:
                if self.hue_client.set_light_state(identifier, target_state):
                    return True
            except Exception as exc:
                logger.error(f"Hue group handler direct set failed for '{identifier}': {exc}")

            # Fallback: resolve by name or alternate id
            try:
                lights = self.hue_client.get_lights()
            except Exception as exc:
                logger.error(f"Hue group handler failed to fetch lights: {exc}")
                return False

            identifier_lower = identifier.lower()
            for light in lights:
                light_id = str(light.get('id', '')).strip()
                light_name = str(light.get('name', '')).strip()
                if not light_id and not light_name:
                    continue
                if identifier == light_id or identifier_lower == light_name.lower():
                    try:
                        return self.hue_client.set_light_state(light_id, target_state)
                    except Exception as exc:
                        logger.error(f"Hue group handler failed to set light '{light_id}' resolved from '{identifier}': {exc}")
                        return False

            logger.warning(f"Hue group handler could not resolve identifier '{identifier}'")
            return False

    def _serialize_hue_light(self, light_data: Dict[str, Any]) -> Dict[str, Any]:
        return {
            'id': light_data.get('id'),
            'name': light_data.get('name'),
            'is_on': bool(light_data.get('state')),
            'reachable': bool(light_data.get('reachable', True))
        }

    def _setup_additional_routes(self):
        """Setup additional API routes for MP3, status, yt-dlp resolver."""

        # MP3 file management endpoints
        @self.app.route('/mp3-files', methods=['GET'])
        def get_mp3_files():
            """Get list of MP3 files."""
            if not self.alexa_device_manager:
                logger.warning("MP3 file list requested but Alexa manager is unavailable")
                return jsonify({
                    'success': False,
                    'error': 'MP3 management is not enabled on this server'
                }), 503
            try:
                files = self.alexa_device_manager.list_mp3_files()
                
                return jsonify({
                    'success': True,
                    'files': files,
                    'count': len(files)
                })
                
            except Exception as e:
                logger.error(f"Error listing MP3 files: {e}")
                return jsonify({
                    'success': False,
                    'error': str(e)
                }), 500
        
        @self.app.route('/upload-mp3', methods=['POST'])
        def upload_mp3():
            """Upload an MP3 file."""
            if not self.alexa_device_manager:
                logger.warning("Attempt to upload MP3 while Alexa manager is unavailable")
                return jsonify({
                    'success': False,
                    'error': 'MP3 management is not enabled on this server'
                }), 503
            try:
                if 'file' not in request.files:
                    raise BadRequest("No file provided")
                
                file = request.files['file']
                if file.filename == '':
                    raise BadRequest("No file selected")
                
                # Validate file type
                allowed_extensions = ['.mp3', '.m4a']
                if not any(file.filename.lower().endswith(ext) for ext in allowed_extensions):
                    raise BadRequest("Only MP3 and M4A files are allowed")
                
                # Secure filename
                filename = secure_filename(file.filename)
                if not filename:
                    raise BadRequest("Invalid filename")
                
                # Save file
                mp3_directory = Path(self.alexa_device_manager.mp3_directory)
                file_path = mp3_directory / filename
                
                # Check if file already exists
                if file_path.exists():
                    return jsonify({
                        'success': False,
                        'error': f"File '{filename}' already exists"
                    }), 409
                
                file.save(str(file_path))
                
                return jsonify({
                    'success': True,
                    'message': f"File '{filename}' uploaded successfully",
                    'filename': filename
                }), 201
                
            except BadRequest as e:
                return jsonify({
                    'success': False,
                    'error': str(e)
                }), 400
            except Exception as e:
                logger.error(f"Error uploading file: {e}")
                return jsonify({
                    'success': False,
                    'error': str(e)
                }), 500
        
        @self.app.route('/mp3-files/<filename>', methods=['DELETE'])
        def delete_mp3_file(filename):
            """Delete an MP3 file."""
            if not self.alexa_device_manager:
                logger.warning("Attempt to delete MP3 while Alexa manager is unavailable")
                return jsonify({
                    'success': False,
                    'error': 'MP3 management is not enabled on this server'
                }), 503
            try:
                # Secure filename
                filename = secure_filename(filename)
                if not filename:
                    raise BadRequest("Invalid filename")
                
                mp3_directory = Path(self.alexa_device_manager.mp3_directory)
                file_path = mp3_directory / filename
                
                if not file_path.exists():
                    raise NotFound(f"File '{filename}' not found")
                
                file_path.unlink()
                
                return jsonify({
                    'success': True,
                    'message': f"File '{filename}' deleted successfully"
                })
                
            except NotFound as e:
                return jsonify({
                    'success': False,
                    'error': str(e)
                }), 404
            except Exception as e:
                logger.error(f"Error deleting file: {e}")
                return jsonify({
                    'success': False,
                    'error': str(e)
                }), 500
        
        @self.app.route('/mp3-files/<filename>', methods=['GET'])
        def download_mp3_file(filename):
            """Download an MP3 file."""
            if not self.alexa_device_manager:
                logger.warning("Attempt to download MP3 while Alexa manager is unavailable")
                return jsonify({
                    'success': False,
                    'error': 'MP3 management is not enabled on this server'
                }), 503
            try:
                # Secure filename
                filename = secure_filename(filename)
                if not filename:
                    raise BadRequest("Invalid filename")
                
                mp3_directory = Path(self.alexa_device_manager.mp3_directory)
                file_path = mp3_directory / filename
                
                if not file_path.exists():
                    raise NotFound(f"File '{filename}' not found")
                
                return send_file(
                    str(file_path),
                    as_attachment=True,
                    download_name=filename,
                    mimetype='audio/mpeg'
                )
                
            except NotFound as e:
                return jsonify({
                    'success': False,
                    'error': str(e)
                }), 404
            except Exception as e:
                logger.error(f"Error downloading file: {e}")
                return jsonify({
                    'success': False,
                    'error': str(e)
                }), 500
        
        # System management endpoints
        @self.app.route('/restart-bridge', methods=['POST'])
        def restart_bridge():
            """Restart the HomeKit bridge service."""
            if not self.service_unit_name:
                logger.warning("Restart requested but service name is not configured")
                return jsonify({
                    'success': False,
                    'error': 'Bridge restart is not configured on this host'
                }), 503

            if not self.systemctl_available:
                logger.warning("Restart requested but systemctl is not available")
                return jsonify({
                    'success': False,
                    'error': 'systemctl is not available on this host'
                }), 503

            restart_result = self._restart_bridge_service()

            if restart_result.get('success'):
                return jsonify({
                    'success': True,
                    'message': f"Restart initiated for '{restart_result.get('service_unit')}'",
                    'service': restart_result.get('service_unit'),
                    'command': restart_result.get('command'),
                    'stdout': restart_result.get('stdout')
                }), 202

            status_code = restart_result.get('status_code', 500)
            return jsonify({
                'success': False,
                'error': restart_result.get('error', 'Failed to restart bridge'),
                'service': restart_result.get('service_unit'),
                'command': restart_result.get('command'),
                'details': restart_result.get('details')
            }), status_code

        @self.app.route('/status', methods=['GET'])
        def get_system_status():
            """Get system status."""
            try:
                status_payload = {
                    'service': 'MiLumoHomeKit',
                    'version': '2.0.0',
                    'api_server': {
                        'host': self.host,
                        'port': self.port,
                        'running': self.running
                    },
                    'capabilities': {
                        'alexa': bool(self.alexa_device_manager),
                        'hue': bool(self.hue_client)
                    }
                }

                if self.alexa_device_manager:
                    status_payload['alexa_devices'] = self.alexa_device_manager.get_status()
                else:
                    status_payload['alexa_devices'] = None

                if self.alexa_event_gateway:
                    status_payload['alexa_event_gateway'] = self.alexa_event_gateway.health_payload(
                        trigger_device_count=len(
                            self.alexa_event_gateway.build_trigger_endpoints(
                                self.alexa_device_manager.get_devices() if self.alexa_device_manager else []
                            )
                        )
                    )
                else:
                    status_payload['alexa_event_gateway'] = None

                if self.hue_client:
                    try:
                        hue_lights = self.hue_client.get_lights()
                        status_payload['hue_lights'] = {
                            'count': len(hue_lights),
                            'reachable': sum(1 for light in hue_lights if light.get('reachable', True)),
                            'names': [light.get('name') for light in hue_lights]
                        }
                    except Exception as exc:  # Hue client may raise various exceptions
                        logger.error(f"Error gathering Hue status: {exc}")
                        status_payload['hue_lights'] = {
                            'error': str(exc)
                        }
                else:
                    status_payload['hue_lights'] = None

                return jsonify({
                    'success': True,
                    'status': status_payload
                })
                
            except Exception as e:
                logger.error(f"Error getting status: {e}")
                return jsonify({
                    'success': False,
                    'error': str(e)
                }), 500
        
        @self.app.route('/test-audio', methods=['POST'])
        def test_audio():
            """Test audio output."""
            if not self.alexa_device_manager:
                logger.warning("Audio test requested but Alexa manager is unavailable")
                return jsonify({
                    'success': False,
                    'error': 'Audio playback is not available on this server'
                }), 503
            try:
                data = request.get_json(silent=True) or {}
                test_file = data.get('file', 'angel_on.mp3')  # Default test file
                
                # Check if test file exists
                mp3_directory = Path(self.alexa_device_manager.mp3_directory)
                file_path = mp3_directory / test_file
                
                if not file_path.exists():
                    return jsonify({
                        'success': False,
                        'error': f"Test file '{test_file}' not found"
                    }), 404
                
                # Use MP3 player directly
                if self.alexa_device_manager.mp3_player:
                    success = self.alexa_device_manager.mp3_player.play_mp3(str(file_path))
                    
                    return jsonify({
                        'success': success,
                        'message': f"Audio test {'successful' if success else 'failed'}",
                        'file': test_file
                    })
                else:
                    return jsonify({
                        'success': False,
                        'error': "MP3 player not available"
                    }), 500
                    
            except Exception as e:
                logger.error(f"Error testing audio: {e}")
                return jsonify({
                    'success': False,
                    'error': str(e)
                }), 500
        
        # yt-dlp resolver for YouTube format metadata
        @self.app.route('/yt-dlp/resolve', methods=['GET'])
        def yt_dlp_resolve():
            url = request.args.get('url', '')
            if not url:
                return jsonify({'error': 'missing url'}), 400

            try:
                result = subprocess.run(
                    ["yt-dlp", "-j", "--skip-download", "--no-warnings", "--no-playlist", url],
                    capture_output=True, text=True, timeout=60
                )
                if result.returncode != 0:
                    err = (result.stderr or result.stdout or "yt-dlp failed").strip()[:500]
                    logger.error(f"yt-dlp error for {url}: {err}")
                    return jsonify({'error': err}), 502

                info = json.loads(result.stdout)
                formats = []
                seen = set()
                for item in info.get("formats") or []:
                    media_url = item.get("url")
                    ext = (item.get("ext") or "").lower()
                    if not media_url or not media_url.startswith("http"):
                        continue
                    if item.get("vcodec") == "none" and item.get("acodec") == "none":
                        continue
                    key = (item.get("format_id"), media_url)
                    if key in seen:
                        continue
                    seen.add(key)

                    height = item.get("height")
                    resolution = item.get("resolution") or (f"{height}p" if height else "")
                    note = item.get("format_note") or item.get("quality") or ""
                    label_parts = [str(part) for part in [note, resolution] if part]
                    filesize = item.get("filesize") or item.get("filesize_approx")
                    size_label = ""
                    if filesize:
                        try:
                            size = float(filesize)
                            units = ["B", "KB", "MB", "GB"]
                            idx = 0
                            while size >= 1024 and idx < len(units) - 1:
                                size /= 1024
                                idx += 1
                            size_label = f"{size:.1f} {units[idx]}"
                        except (ValueError, TypeError):
                            pass

                    formats.append({
                        "id": item.get("format_id"),
                        "ext": ext or "mp4",
                        "url": media_url,
                        "label": " ".join(label_parts),
                        "formatNote": note,
                        "resolution": resolution,
                        "height": height,
                        "fileSizeLabel": size_label,
                    })

                formats.sort(key=lambda fmt: fmt.get("height") or 0, reverse=True)

                duration_text = ""
                duration = info.get("duration")
                if duration:
                    try:
                        seconds = int(duration)
                        hours, remainder = divmod(seconds, 3600)
                        minutes, secs = divmod(remainder, 60)
                        if hours:
                            duration_text = f"{hours}:{minutes:02d}:{secs:02d}"
                        else:
                            duration_text = f"{minutes}:{secs:02d}"
                    except (ValueError, TypeError):
                        pass

                return jsonify({
                    "title": info.get("title"),
                    "extractor": info.get("extractor_key") or info.get("extractor"),
                    "durationText": duration_text,
                    "formats": formats[:40],
                })
            except subprocess.TimeoutExpired:
                return jsonify({'error': 'yt-dlp timed out after 60s'}), 504
            except json.JSONDecodeError:
                return jsonify({'error': 'yt-dlp returned invalid JSON'}), 502
            except Exception as exc:
                logger.error(f"yt-dlp resolver error: {exc}")
                return jsonify({'error': str(exc)}), 502

        # Error handlers
        @self.app.errorhandler(404)
        def not_found(error):
            return jsonify({
                'success': False,
                'error': 'Endpoint not found'
            }), 404
        
        @self.app.errorhandler(405)
        def method_not_allowed(error):
            return jsonify({
                'success': False,
                'error': 'Method not allowed'
            }), 405
        
        @self.app.errorhandler(500)
        def internal_error(error):
            return jsonify({
                'success': False,
                'error': 'Internal server error'
            }), 500

    def _resolve_frontend_dir(self) -> Optional[Path]:
        """
        Locate the directory that contains the lightweight web UI.
        
        Returns:
            Path to directory containing index.html, or None if not found.
        """
        candidates = []
        env_override = os.environ.get('MILUMO_FRONTEND_DIR') or os.environ.get('MILUMO_WEBUI_DIR')
        if env_override:
            candidates.append(Path(env_override))

        candidates.extend([
            self.project_root / 'webui',
            self.project_root / 'frontend' / 'dist'
        ])

        for candidate in candidates:
            try:
                candidate_path = candidate.expanduser()
            except AttributeError:
                candidate_path = Path(candidate).expanduser()

            try:
                if candidate_path.is_dir() and (candidate_path / 'index.html').is_file():
                    return candidate_path.resolve()
            except OSError as exc:
                logger.debug(f"Skipping frontend candidate {candidate_path}: {exc}")

        return None

    def _execute_alexa_trigger_command(self, device_name: str, command: str, _device: Any) -> bool:
        """Execute an Alexa trigger command through the Smart Home event gateway."""
        if not self.alexa_smarthome_bridge:
            logger.error("Alexa trigger requested but Smart Home bridge is unavailable")
            return False
        return self.alexa_smarthome_bridge.send_trigger_event(device_name, command)

    def _resolve_service_name(self, configured_name: Optional[str]) -> Optional[str]:
        """
        Resolve the service name to manage for bridge restarts.

        Priority: explicit argument > environment variable > default value.
        An empty string disables service management.
        """
        if configured_name is not None:
            configured_name = configured_name.strip()
            return configured_name or None

        env_name = os.environ.get('MILUMO_BRIDGE_SERVICE')
        if env_name is not None:
            env_name = env_name.strip()
            return env_name or None

        return 'milumohomekit'

    def _normalize_service_name(self, service_name: Optional[str]) -> Optional[str]:
        """Ensure the systemd unit name includes the .service suffix."""
        if not service_name:
            return None
        if service_name.endswith('.service'):
            return service_name
        return f"{service_name}.service"

    def _get_bridge_service_health(self) -> Dict[str, Any]:
        """Gather health information for the managed systemd service."""
        if not self.service_unit_name:
            return {
                'available': False,
                'reason': 'service name not configured'
            }

        if not self.systemctl_available:
            return {
                'available': False,
                'service_unit': self.service_unit_name,
                'reason': 'systemctl not available on host'
            }

        command = ['systemctl', 'is-active', self.service_unit_name]
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                check=False,
                timeout=5
            )
            active_state = (result.stdout or result.stderr).strip() or 'unknown'
            return {
                'available': True,
                'service_unit': self.service_unit_name,
                'active_state': active_state,
                'return_code': result.returncode
            }
        except subprocess.TimeoutExpired as exc:
            logger.error(f"Timeout checking service health for '{self.service_unit_name}': {exc}")
            return {
                'available': True,
                'service_unit': self.service_unit_name,
                'active_state': 'unknown',
                'error': 'timeout',
                'return_code': None
            }
        except FileNotFoundError as exc:
            logger.error(f"systemctl not found while checking health: {exc}")
            self.systemctl_available = False
            return {
                'available': False,
                'service_unit': self.service_unit_name,
                'reason': 'systemctl not found on host'
            }
        except Exception as exc:
            logger.error(f"Unexpected error checking service health for '{self.service_unit_name}': {exc}")
            return {
                'available': True,
                'service_unit': self.service_unit_name,
                'active_state': 'unknown',
                'error': str(exc),
                'return_code': None
            }

    def _restart_bridge_service(self) -> Dict[str, Any]:
        """Execute a restart of the managed systemd service."""
        if not self.service_unit_name or not self.systemctl_available:
            return {
                'success': False,
                'service_unit': self.service_unit_name,
                'error': 'Bridge restart not available on this host',
                'status_code': 503
            }

        command = ['systemctl', 'restart', self.service_unit_name]
        if self.use_sudo_for_restart:
            command.insert(0, 'sudo')

        command_repr = ' '.join(command)

        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                check=True,
                timeout=self.restart_timeout
            )
            logger.info(f"Bridge restart triggered via systemctl for '{self.service_unit_name}'")
            return {
                'success': True,
                'service_unit': self.service_unit_name,
                'command': command_repr,
                'stdout': result.stdout.strip()
            }
        except subprocess.TimeoutExpired as exc:
            logger.error(f"Timeout restarting bridge service '{self.service_unit_name}': {exc}")
            return {
                'success': False,
                'service_unit': self.service_unit_name,
                'command': command_repr,
                'error': 'Restart command timed out',
                'details': str(exc),
                'status_code': 504
            }
        except subprocess.CalledProcessError as exc:
            logger.error(f"Failed to restart bridge service '{self.service_unit_name}': {exc.stderr or exc}")
            return {
                'success': False,
                'service_unit': self.service_unit_name,
                'command': command_repr,
                'error': (exc.stderr or exc.stdout or str(exc)).strip() or 'systemctl restart failed',
                'details': exc.stdout.strip() if exc.stdout else None,
                'status_code': 500
            }
        except Exception as exc:
            logger.error(f"Unexpected error restarting bridge service '{self.service_unit_name}': {exc}")
            return {
                'success': False,
                'service_unit': self.service_unit_name,
                'command': command_repr,
                'error': str(exc),
                'status_code': 500
            }
    
    def start(self):
        """Start the REST API server in a separate thread."""
        if self.running:
            logger.warning("REST API server is already running")
            return
        
        def run_server():
            try:
                logger.info(f"Starting REST API server on {self.host}:{self.port}")
                self.running = True
                self.app.run(
                    host=self.host,
                    port=self.port,
                    debug=False,
                    use_reloader=False,
                    threaded=True
                )
            except Exception as e:
                logger.error(f"Error running REST API server: {e}")
            finally:
                self.running = False
        
        self.server_thread = threading.Thread(target=run_server, daemon=True)
        self.server_thread.start()
        
        logger.info(f"REST API server started on thread {self.server_thread.name}")
    
    def stop(self):
        """Stop the REST API server."""
        if not self.running:
            logger.info("REST API server is not running")
            return
        
        logger.info("Stopping REST API server...")
        self.running = False
        
        # Note: Flask development server doesn't have a clean shutdown method
        # In production, we would use a proper WSGI server like Gunicorn
        
        if self.server_thread and self.server_thread.is_alive():
            self.server_thread.join(timeout=2)
        
        logger.info("REST API server stopped")
    
    def is_running(self) -> bool:
        """Check if the server is running."""
        return self.running
