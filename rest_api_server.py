"""
REST API Server for MiLumoHomeKit
Provides HTTP endpoints for managing Alexa devices and MP3 files.
"""

import logging
import os
import hmac
import threading
import json
import subprocess
import shutil
import secrets
import tempfile
import requests
from typing import Optional, Dict, Any, TYPE_CHECKING
from pathlib import Path
from audit_log import AuditLog
from device_schema import validate_devices_config

from flask import Flask, request, jsonify, send_file, redirect, Response
import re
import io
import zipfile
from urllib.parse import urljoin, urlparse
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

try:
    from notification_manager import NotificationManager
except ImportError:  # pragma: no cover
    NotificationManager = None  # type: ignore

try:
    from alexa_tts_manager import AlexaTTSManager
except ImportError:  # pragma: no cover
    AlexaTTSManager = None  # type: ignore

try:
    from connection_health import ConnectionHealthService, build_connection_snapshot
except ImportError:  # pragma: no cover
    ConnectionHealthService = None  # type: ignore
    build_connection_snapshot = None  # type: ignore

if TYPE_CHECKING:  # pragma: no cover - for type checkers only
    from alexa_device_manager import AlexaDeviceManager
    from tuya_client import TuyaClient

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
        use_sudo_for_restart: bool = True,
        notification_manager: Optional['NotificationManager'] = None,
        alexa_tts_manager: Optional['AlexaTTSManager'] = None,
        tuya_client: Optional['TuyaClient'] = None,
        audit_log: Optional[AuditLog] = None,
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
            notification_manager: NotificationManager instance (ntfy push notifications)
            alexa_tts_manager: AlexaTTSManager instance (Alexa TTS announcements)
        """
        self.alexa_device_manager = alexa_device_manager
        self.hue_client = hue_client
        self.notification_manager = notification_manager
        self.alexa_tts_manager = alexa_tts_manager
        self.tuya_client = tuya_client
        self.hue_lock = threading.Lock()
        self.port = port
        self.host = host
        # Optional bridge back-reference for reconnect / health status
        self.bridge_ref = None
        self.connection_health = None
        self._tts_auth_lock = threading.Lock()
        self._tts_auth_job: Dict[str, Any] = {
            "state": "idle",
            "proxy_url": None,
            "proxy_ip": None,
            "proxy_port": 3001,
            "started_at": None,
            "finished_at": None,
            "success": None,
            "error": None,
            "result": None,
        }
        self.app = Flask(__name__)
        # Management routes are protected whenever this token is set.  Alexa
        # directives and OAuth must remain reachable by the Alexa service.
        # ``MILUMO_MANAGEMENT_TOKEN`` remains a backwards-compatible alias for
        # the full administrator token.
        self.admin_token = (
            os.environ.get('MILUMO_ADMIN_TOKEN', '').strip()
            or os.environ.get('MILUMO_MANAGEMENT_TOKEN', '').strip()
        )
        self.management_token = self.admin_token
        self.operator_token = os.environ.get('MILUMO_OPERATOR_TOKEN', '').strip()
        self.automation_token = os.environ.get('MILUMO_AUTOMATION_TOKEN', '').strip()
        # A dedicated voice token is narrower than an operator token: it may
        # read device state and execute device/Hue control commands, but it
        # cannot administer the bridge or call unrelated management routes.
        self.voice_token = os.environ.get('MILUMO_VOICE_TOKEN', '').strip()
        self.operator_permissions = {
            item.strip().lower()
            for item in os.environ.get('MILUMO_OPERATOR_PERMISSIONS', 'read,control').split(',')
            if item.strip()
        }
        self.server_thread = None
        self.running = False
        self.use_sudo_for_restart = use_sudo_for_restart
        self.restart_timeout = restart_timeout
        self.service_name = self._resolve_service_name(service_name)
        self.service_unit_name = self._normalize_service_name(self.service_name)
        self.systemctl_available = shutil.which('systemctl') is not None
        self.project_root = Path(__file__).resolve().parent
        self.tm_scripts_token = os.environ.get('TM_SCRIPTS_TOKEN', '').strip()
        tm_dir = os.environ.get('TM_SCRIPTS_DIR', '').strip()
        self.tm_scripts_dir = Path(tm_dir).expanduser() if tm_dir else (self.project_root / 'userscripts')
        # Public origin used to rewrite @downloadURL/@updateURL (no trailing slash).
        # Example: https://alexaapi.gic.mx
        self.tm_public_base_url = os.environ.get('TM_PUBLIC_BASE_URL', '').strip().rstrip('/')
        self.audit_log = audit_log or AuditLog(self.project_root / 'config')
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
                discovery_status_path=self.project_root / 'config' / 'alexa_discovery_status.json',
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
        self._setup_management_auth()

        if self.alexa_device_manager and self.hue_client:
            self._register_hue_group_handler()
        if self.alexa_device_manager and self.alexa_smarthome_bridge:
            try:
                self.alexa_device_manager.register_trigger_command_handler(self._execute_alexa_trigger_command)
            except Exception as exc:
                logger.error(f"Failed to register Alexa trigger command handler: {exc}")

        if self.alexa_device_manager and self.alexa_tts_manager:
            try:
                self.alexa_device_manager.register_say_command_handler(self._execute_alexa_say_command)
            except Exception as exc:
                logger.error(f"Failed to register Alexa say command handler: {exc}")
        
        logger.info(f"REST API server initialized on {host}:{port}")
        if self.tm_scripts_token:
            logger.info(
                "Tampermonkey userscripts enabled: dir=%s public_base=%s",
                self.tm_scripts_dir,
                self.tm_public_base_url or "(request host)",
            )
        else:
            logger.info("Tampermonkey userscripts disabled (TM_SCRIPTS_TOKEN not set)")


    # ------------------------------------------------------------------
    # Tampermonkey userscript publishing (discrete path on existing API)
    # ------------------------------------------------------------------

    def _tm_token_ok(self, token: str) -> bool:
        """Constant-time check of the path token against TM_SCRIPTS_TOKEN."""
        expected = self.tm_scripts_token
        if not expected or not token:
            return False
        return hmac.compare_digest(token, expected)

    def _tm_public_origin(self) -> str:
        """Origin used in rewritten @downloadURL/@updateURL headers."""
        if self.tm_public_base_url:
            return self.tm_public_base_url
        # Fallback for local/dev: scheme + host from the current request.
        return request.host_url.rstrip('/')

    @staticmethod
    def _guess_lan_ipv4() -> Optional[str]:
        """Best-effort Pi LAN address for browser-reachable proxy URLs."""
        import socket

        # Prefer a UDP connect trick — no packets need to be delivered.
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                sock.connect(('8.8.8.8', 80))
                ip = sock.getsockname()[0]
                if ip and not ip.startswith('127.'):
                    return ip
            finally:
                sock.close()
        except Exception:
            pass
        try:
            for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
                ip = info[4][0]
                if ip and not ip.startswith('127.'):
                    return ip
        except Exception:
            pass
        return None

    def _resolve_tts_proxy_ip(self, requested: Optional[str] = None) -> str:
        """Pick a host phones/laptops can open for the Amazon login proxy.

        ``raspberrypi.local`` often fails on iOS/macOS (mDNS flaky). Prefer a
        real LAN IPv4 such as 192.168.x.x.
        """
        candidate = (requested or '').strip()
        lan = self._guess_lan_ipv4()

        def _is_usable_ip(value: str) -> bool:
            if not value or value in {'localhost', '127.0.0.1', '::1'}:
                return False
            if value.endswith('.local'):
                return False
            # crude IPv4 check
            parts = value.split('.')
            if len(parts) == 4 and all(p.isdigit() and 0 <= int(p) <= 255 for p in parts):
                return not value.startswith('127.')
            return False

        if _is_usable_ip(candidate):
            return candidate
        if lan:
            return lan
        # Last resort: request host if it is an IP; else localhost (Pi-only)
        host = ''
        try:
            host = (request.host or '').split(':')[0]
        except Exception:
            host = ''
        if _is_usable_ip(host):
            return host
        return candidate or lan or '127.0.0.1'

    def _tm_script_public_url(self, token: str, filename: str) -> str:
        return f"{self._tm_public_origin()}/tm/{token}/scripts/{filename}"

    def _tm_safe_script_path(self, filename: str) -> Optional[Path]:
        """Resolve a userscript path; reject traversal and non-.user.js names."""
        if not filename or '/' in filename or '\\' in filename or filename in {'.', '..'}:
            return None
        if not filename.endswith('.user.js'):
            return None
        # Only allow simple characters (matches our slugified filenames).
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._+-]*\.user\.js', filename):
            return None
        base = self.tm_scripts_dir.resolve()
        path = (base / filename).resolve()
        try:
            path.relative_to(base)
        except ValueError:
            return None
        return path

    def _tm_list_scripts(self):
        """Return sorted list of .user.js basenames in the userscripts directory."""
        if not self.tm_scripts_dir.is_dir():
            return []
        return sorted(
            p.name for p in self.tm_scripts_dir.iterdir()
            if p.is_file() and p.name.endswith('.user.js')
        )

    @staticmethod
    def _tm_rewrite_userscript_headers(content: str, public_url: str) -> str:
        """Ensure @downloadURL / @updateURL point at the Pi-published URL."""
        match = re.search(
            r'(//\s*==UserScript==)(.*?)(//\s*==/UserScript==)',
            content,
            re.S,
        )
        if not match:
            return content

        start, body, end = match.group(1), match.group(2), match.group(3)
        kept = []
        for line in body.splitlines(keepends=True):
            if re.match(r'//\s*@(downloadURL|updateURL)\b', line.strip()):
                continue
            kept.append(line)
        if kept and not kept[-1].endswith('\n'):
            kept[-1] += '\n'
        kept.append(f'// @downloadURL  {public_url}\n')
        kept.append(f'// @updateURL    {public_url}\n')
        new_header = start + ''.join(kept) + end
        return content[:match.start()] + new_header + content[match.end():]

    def _tm_read_rewritten_script(self, token, filename):
        # type: (str, str) -> tuple
        """Return (content, error). content is rewritten userscript source."""
        path = self._tm_safe_script_path(filename)
        if path is None:
            return None, 'Invalid script name'
        if not path.is_file():
            return None, f"Script '{filename}' not found"
        try:
            raw = path.read_text(encoding='utf-8', errors='replace')
        except OSError as exc:
            logger.error("Failed reading userscript %s: %s", path, exc)
            return None, 'Failed to read script'
        public_url = self._tm_script_public_url(token, filename)
        return self._tm_rewrite_userscript_headers(raw, public_url), None

    def _tm_build_import_zip(self, token: str) -> bytes:
        """Build a Tampermonkey-importable zip of all scripts with rewritten URLs."""
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
            for name in self._tm_list_scripts():
                content, err = self._tm_read_rewritten_script(token, name)
                if err or content is None:
                    logger.warning("Skipping %s in export zip: %s", name, err)
                    continue
                zf.writestr(name, content)
        return buf.getvalue()


    def _setup_management_auth(self) -> None:
        public_exact = {'/', '/health', '/alexa', '/alexa/smarthome', '/alexa/smarthome/health'}
        public_prefixes = ('/oauth/', '/mercadolibre/', '/tm/', '/downloads/')

        def required_permission() -> str:
            path = request.path
            method = request.method.upper()
            if path.startswith('/alexa-devices'):
                control_suffixes = ('/command', '/channel', '/toggle')
                return 'control' if method == 'POST' and path.endswith(control_suffixes) else ('read' if method == 'GET' else 'admin')
            if path.startswith('/hue-lights'):
                return 'control' if method == 'POST' and path.endswith('/state') else ('read' if method == 'GET' else 'admin')
            if path == '/tuya/devices':
                return 'read'
            if path == '/tuya/refresh' and method == 'POST':
                return 'control'
            if path == '/automations':
                return 'read' if method == 'GET' else 'admin'
            if path in {
                '/status',
                '/diagnostics',
                '/connections',
                '/management/access',
                '/alexa/say/status',
                '/alexa/say/devices',
                '/alexa/say/auth/status',
                '/notify/history',
            }:
                return 'read'
            if path == '/alexa/say' and method == 'POST':
                return 'control'
            if path == '/notify' and method == 'POST':
                return 'control'
            if path == '/notify/history' and method == 'GET':
                return 'read'
            if path == '/alexa/say/auth' and method == 'POST':
                return 'admin'
            if path == '/connections/check' and method == 'POST':
                return 'admin'
            if path in {'/mp3-files', '/upload-mp3'} or path.startswith('/mp3-files/'):
                return 'read' if method == 'GET' else 'admin'
            return 'admin'

        @self.app.before_request
        def require_management_token():
            if request.path in public_exact or request.path.startswith(public_prefixes):
                return None
            if not self.admin_token and not self.operator_token and not self.automation_token and not self.voice_token:
                # Loopback-only deployments are safe by default. Refuse an
                # unauthenticated management service on a network interface.
                if self.host not in {'127.0.0.1', '::1', 'localhost'}:
                    return jsonify({'success': False, 'error': 'MILUMO_MANAGEMENT_TOKEN is required for network management access'}), 503
                return None
            provided = request.headers.get('Authorization', '').removeprefix('Bearer ').strip()
            role = None
            if self.admin_token and hmac.compare_digest(provided, self.admin_token):
                role = 'admin'
            elif self.operator_token and hmac.compare_digest(provided, self.operator_token):
                role = 'operator'
            elif self.automation_token and hmac.compare_digest(provided, self.automation_token):
                role = 'automation'
            elif self.voice_token and hmac.compare_digest(provided, self.voice_token):
                role = 'voice'
            if role is None:
                return jsonify({'success': False, 'error': 'Management authentication required'}), 401
            permission = required_permission()
            if role == 'operator' and permission not in self.operator_permissions:
                return jsonify({'success': False, 'error': 'This operation requires administrator permission'}), 403
            if role == 'automation' and not (
                (request.path == '/notify' and request.method == 'POST')
                or (request.path == '/alexa/say' and request.method == 'POST')
            ):
                return jsonify({'success': False, 'error': 'Automation token is limited to notifications and Alexa TTS'}), 403
            if role == 'voice':
                voice_read = {
                    '/status',
                    '/alexa-devices',
                    '/hue-lights',
                    '/tuya/devices',
                    '/management/access',
                }
                voice_control = (
                    (
                        request.path.startswith('/alexa-devices/')
                        and request.path.endswith(('/command', '/channel', '/toggle'))
                        and request.method == 'POST'
                    )
                    or (
                        request.path.startswith('/hue-lights/')
                        and request.path.endswith('/state')
                        and request.method == 'POST'
                    )
                )
                voice_state_read = (
                    request.path.startswith('/alexa-devices/')
                    and request.path.endswith('/state')
                    and request.method == 'GET'
                )
                if request.path not in voice_read and not voice_control and not voice_state_read:
                    return jsonify({'success': False, 'error': 'Voice token is limited to device reads and control'}), 403
            request.milumo_role = role
            return None
    
    def _setup_routes(self):
        """Setup all API routes."""

        @self.app.route('/management/access', methods=['GET'])
        def management_access():
            """Describe the authenticated role without exposing any token."""
            return jsonify({
                'success': True,
                'role': getattr(request, 'milumo_role', 'local'),
                'operator_permissions': sorted(self.operator_permissions),
            })

        @self.app.route('/management/tokens/operator', methods=['POST'])
        def rotate_operator_token():
            """Generate an operator token; administrator authentication is required."""
            role = getattr(request, 'milumo_role', 'local')
            if self.admin_token and role != 'admin':
                return jsonify({'success': False, 'error': 'Administrator token required'}), 403
            token = secrets.token_urlsafe(32)
            self.operator_token = token
            env_path = self.project_root / 'config' / 'milumo.env'
            lines = env_path.read_text(encoding='utf-8').splitlines() if env_path.exists() else []
            kept = [line for line in lines if not line.startswith('MILUMO_OPERATOR_TOKEN=')]
            kept.append(f'MILUMO_OPERATOR_TOKEN={token}')
            env_path.parent.mkdir(parents=True, exist_ok=True)
            temp_path = env_path.with_suffix('.env.tmp')
            temp_path.write_text('\n'.join(kept) + '\n', encoding='utf-8')
            os.chmod(temp_path, 0o600)
            os.replace(temp_path, env_path)
            return jsonify({
                'success': True,
                'role': 'operator',
                'token': token,
                'message': 'Save this token now. It will not be shown again by the server.',
            })

        @self.app.route('/management/tokens/automation', methods=['POST'])
        def rotate_automation_token():
            """Generate a token limited to event notifications and Alexa TTS."""
            if getattr(request, 'milumo_role', 'local') != 'admin':
                return jsonify({'success': False, 'error': 'Administrator token required'}), 403
            token = secrets.token_urlsafe(32)
            self.automation_token = token
            env_path = self.project_root / 'config' / 'milumo.env'
            lines = env_path.read_text(encoding='utf-8').splitlines() if env_path.exists() else []
            kept = [line for line in lines if not line.startswith('MILUMO_AUTOMATION_TOKEN=')]
            kept.append(f'MILUMO_AUTOMATION_TOKEN={token}')
            env_path.parent.mkdir(parents=True, exist_ok=True)
            temp_path = env_path.with_suffix('.env.tmp')
            temp_path.write_text('\n'.join(kept) + '\n', encoding='utf-8')
            os.chmod(temp_path, 0o600)
            os.replace(temp_path, env_path)
            return jsonify({
                'success': True,
                'role': 'automation',
                'token': token,
                'scope': ['/notify', '/alexa/say'],
                'message': 'Save this token now. It will not be shown again by the server.',
            })

        @self.app.route('/management/operator-permissions', methods=['PUT'])
        def update_operator_permissions():
            """Set the operator role permissions; administrator only."""
            data = request.get_json(silent=True) or {}
            permissions = data.get('permissions')
            allowed = {'read', 'control', 'admin'}
            if not isinstance(permissions, list) or not all(str(item).lower() in allowed for item in permissions):
                return jsonify({'success': False, 'error': 'permissions must be a list containing read, control, and/or admin'}), 400
            self.operator_permissions = {str(item).lower() for item in permissions}
            env_path = self.project_root / 'config' / 'milumo.env'
            lines = env_path.read_text(encoding='utf-8').splitlines() if env_path.exists() else []
            kept = [line for line in lines if not line.startswith('MILUMO_OPERATOR_PERMISSIONS=')]
            kept.append(f"MILUMO_OPERATOR_PERMISSIONS={','.join(sorted(self.operator_permissions))}")
            env_path.parent.mkdir(parents=True, exist_ok=True)
            temp_path = env_path.with_suffix('.env.tmp')
            temp_path.write_text('\n'.join(kept) + '\n', encoding='utf-8')
            os.chmod(temp_path, 0o600)
            os.replace(temp_path, env_path)
            return jsonify({'success': True, 'operator_permissions': sorted(self.operator_permissions)})

        @self.app.route('/downloads/milumo-admin-skill.zip', methods=['GET'])
        def download_admin_skill():
            """Download the credential-free MiLumo administration skill."""
            skill_dir = self.project_root / 'skills' / 'milumo-admin'
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
                if skill_dir.is_dir():
                    for path in sorted(skill_dir.rglob('*')):
                        if path.is_file():
                            archive.write(path, f'milumo-admin/{path.relative_to(skill_dir)}')
            buf.seek(0)
            return send_file(buf, mimetype='application/zip', as_attachment=True, download_name='milumo-admin-skill.zip')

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
                '/status',
                '/automations'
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

            if self.notification_manager:
                endpoints.extend([
                    '/notify',
                    '/notify/config'
                ])

            if self.alexa_tts_manager:
                endpoints.extend([
                    '/alexa/say',
                    '/alexa/say/status',
                    '/alexa/say/devices',
                    '/alexa/say/config',
                    '/alexa/say/auth',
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
                discovery = self.alexa_smarthome_bridge.get_discovery_status()
                return jsonify({
                    'success': True,
                    'enabled': True,
                    'endpoint_count': len(endpoints),
                    'endpoints': endpoints,
                    'last_discovery': discovery,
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

        @self.app.route('/tuya/devices', methods=['GET'])
        def get_tuya_devices():
            """Return the last Tuya inventory without forcing a cloud refresh."""
            if not self.tuya_client:
                return jsonify({
                    'success': False,
                    'error': 'Tuya integration is not configured on this server'
                }), 503
            devices = getattr(self, '_tuya_devices_cache', [])
            return jsonify({'success': True, 'devices': devices, 'count': len(devices), 'cached': bool(devices)})

        @self.app.route('/tuya/refresh', methods=['POST'])
        def refresh_tuya_devices():
            """Refresh Tuya inventory; do not auto-create Siri devices."""
            if not self.tuya_client:
                return jsonify({
                    'success': False,
                    'error': 'Tuya integration is not configured on this server'
                }), 503
            try:
                discovered = self.tuya_client.get_devices()
                configured_ids = {
                    device.tuya_device_id
                    for device in (self.alexa_device_manager.get_devices() if self.alexa_device_manager else [])
                    if device.tuya_device_id
                }
                inventory = []
                for device in discovered:
                    device_id = str(device.get('id', '')).strip()
                    inventory.append({
                        'id': device_id,
                        'name': device.get('name', ''),
                        'category': device.get('category', ''),
                        'product_id': device.get('product_id', ''),
                        'online': device.get('online'),
                        'configured_in_milumo': device_id in configured_ids,
                    })
                self._tuya_devices_cache = inventory
                return jsonify({
                    'success': True,
                    'devices': inventory,
                    'count': len(inventory),
                    'message': 'Tuya inventory refreshed. New Siri devices still require a name and mapping.'
                })
            except Exception as exc:
                logger.error("Error refreshing Tuya inventory: %s", exc)
                return jsonify({'success': False, 'error': str(exc)}), 502
        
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

        @self.app.route('/integrations/default-browser/import', methods=['POST'])
        def import_default_browser_channels():
            """Import Default Browser tab shortcuts into an existing TV device."""
            if not self.alexa_device_manager:
                return jsonify({'success': False, 'error': 'Alexa device manager is not available on this server'}), 503
            data = request.get_json(silent=True) or {}
            base_url = str(data.get('base_url') or '').strip().rstrip('/')
            remote_token = str(data.get('token') or '').strip()
            device_name = str(data.get('device_name') or '').strip()
            parsed = urlparse(base_url)
            if parsed.scheme not in {'http', 'https'} or not parsed.netloc:
                return jsonify({'success': False, 'error': 'base_url must be an http(s) URL'}), 400
            if not remote_token:
                return jsonify({'success': False, 'error': 'Default Browser remote-control token is required'}), 400
            if not device_name:
                return jsonify({'success': False, 'error': 'device_name is required'}), 400

            device = next(
                (item for item in self.alexa_device_manager.get_devices() if item.name == device_name),
                None,
            )
            if device is None:
                return jsonify({'success': False, 'error': f"Device '{device_name}' not found"}), 404
            if device.type != 'tv':
                return jsonify({'success': False, 'error': f"Device '{device_name}' must have type 'tv'"}), 422

            try:
                response = requests.get(
                    urljoin(base_url + '/', '/remote/config'),
                    headers={'Authorization': f'Bearer {remote_token}'},
                    timeout=10,
                )
                response.raise_for_status()
                remote_config = response.json()
            except Exception as exc:
                logger.warning("Default Browser channel import failed from %s: %s", base_url, exc)
                return jsonify({'success': False, 'error': f'Unable to read Default Browser configuration: {exc}'}), 502

            raw_channels = remote_config.get('channels') if isinstance(remote_config, dict) else None
            if not isinstance(raw_channels, list):
                return jsonify({'success': False, 'error': 'Default Browser returned no channel list'}), 422

            imported_channels: Dict[str, Dict[str, Any]] = {}
            for item in raw_channels:
                if not isinstance(item, dict):
                    continue
                number = str(item.get('number') or '').strip()
                name = str(item.get('name') or '').strip()
                path = str(item.get('path') or '').strip()
                if not number or not name or not path or not path.startswith('/remote/channel/'):
                    continue
                channel_url = urljoin(base_url + '/', path.lstrip('/'))
                imported_channels[number] = {
                    'type': 'url',
                    'name': name,
                    'url': channel_url,
                    'headers': {'Authorization': f'Bearer {remote_token}'},
                    'shortcut_id': str(item.get('shortcutId') or '').strip(),
                    'aliases': [str(alias).strip() for alias in (item.get('aliases') or []) if str(alias).strip()],
                    'source': 'default-browser',
                }

            if not imported_channels:
                return jsonify({'success': False, 'error': 'Default Browser returned no usable channels'}), 422

            if not self.alexa_device_manager.update_device(
                name=device_name,
                channels=imported_channels,
            ):
                return jsonify({'success': False, 'error': f"Failed to update device '{device_name}'"}), 400
            self.audit_log.record(
                'default_browser_channel_import',
                device=device_name,
                source=base_url,
                channel_count=len(imported_channels),
                success=True,
            )
            return jsonify({
                'success': True,
                'device_name': device_name,
                'channel_count': len(imported_channels),
                'channels': imported_channels,
                'message': f"Imported {len(imported_channels)} Default Browser channels into '{device_name}'",
            })
        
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
                if device_type != 'group' and 'commands' not in data and not data.get('tuya_device_id'):
                    raise BadRequest("Missing required field: commands")

                candidate = {
                    'name': data.get('name'),
                    'type': data.get('type'),
                    'commands': data.get('commands', {}),
                    'channels': data.get('channels', {}),
                    'members': data.get('members', []),
                }
                candidate.update({key: data[key] for key in (
                    'tuya_device_id', 'tuya_switch_code', 'tuya_ir_remote_id',
                    'tuya_ir_category_id', 'tuya_ir_key_on', 'tuya_ir_key_off',
                    'tuya_ir_raw', 'tuya_ir_key_id_on', 'tuya_ir_key_id_off',
                    'alexa_exclude') if key in data})
                existing = [device.to_dict() for device in self.alexa_device_manager.get_devices()]
                errors = validate_devices_config({'alexa_devices': existing + [candidate]})
                if errors:
                    return jsonify({'success': False, 'error': 'Validation failed', 'validation_errors': errors}), 422
                
                # Add device
                success = self.alexa_device_manager.add_device(
                    name=data['name'],
                    device_type=data['type'],
                    commands=data.get('commands'),
                    channels=data.get('channels'),
                    members=data.get('members'),
                    **{key: data[key] for key in (
                        'tuya_device_id', 'tuya_switch_code', 'tuya_ir_remote_id',
                        'tuya_ir_category_id', 'tuya_ir_key_on', 'tuya_ir_key_off',
                        'tuya_ir_raw', 'tuya_ir_key_id_on', 'tuya_ir_key_id_off',
                        'alexa_exclude') if key in data},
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

                existing_devices = [device.to_dict() for device in self.alexa_device_manager.get_devices()]
                current = next((device for device in existing_devices if device.get('name') == device_name), None)
                if current is None:
                    return jsonify({'success': False, 'error': f"Device '{device_name}' not found"}), 404
                current.update({key: data[key] for key in (
                    'type', 'commands', 'channels', 'members', 'tuya_device_id', 'tuya_switch_code',
                    'tuya_ir_remote_id', 'tuya_ir_category_id', 'tuya_ir_key_on',
                    'tuya_ir_key_off', 'tuya_ir_raw', 'tuya_ir_key_id_on',
                    'tuya_ir_key_id_off', 'alexa_exclude') if key in data})
                errors = validate_devices_config({'alexa_devices': existing_devices})
                if errors:
                    return jsonify({'success': False, 'error': 'Validation failed', 'validation_errors': errors}), 422
                
                # Update device
                success = self.alexa_device_manager.update_device(
                    name=device_name,
                    device_type=data.get('type'),
                    commands=data.get('commands'),
                    channels=data.get('channels'),
                    members=data.get('members'),
                    **{key: data[key] for key in (
                        'tuya_device_id', 'tuya_switch_code', 'tuya_ir_remote_id',
                        'tuya_ir_category_id', 'tuya_ir_key_on', 'tuya_ir_key_off',
                        'tuya_ir_raw', 'tuya_ir_key_id_on', 'tuya_ir_key_id_off',
                        'alexa_exclude') if key in data},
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
                message = data.get('message')
                if message is not None:
                    logger.info(
                        "REST API: Message override provided for device '%s': %r",
                        device_name,
                        message,
                    )
                success = self.alexa_device_manager.execute_alexa_command(
                    device_name,
                    command,
                    message=message,
                )
                self.audit_log.record('device_command', device=device_name, command=command, success=success, source='management_api')
                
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

        @self.app.route('/alexa-devices/<device_name>/channel', methods=['POST'])
        def select_device_channel(device_name: str):
            """Select a configured channel without exposing its URL or headers."""
            if not self.alexa_device_manager:
                return jsonify({'success': False, 'error': 'Alexa device manager is not available'}), 503
            data = request.get_json(silent=True) or {}
            channel = str(data.get('channel') or '').strip()
            if not channel:
                return jsonify({'success': False, 'error': "JSON field 'channel' is required"}), 400
            try:
                selected = self.alexa_device_manager.execute_channel(device_name, [channel])
                if not selected:
                    return jsonify({'success': False, 'error': f"Channel '{channel}' was not found or failed"}), 400
                key, config = selected
                self.audit_log.record('device_channel', device=device_name, channel=key, success=True, source='management_api')
                return jsonify({
                    'success': True,
                    'device': device_name,
                    'channel': key,
                    'name': str(config.get('name') or key),
                })
            except Exception as exc:
                logger.error("Error selecting channel '%s' for '%s': %s", channel, device_name, exc)
                return jsonify({'success': False, 'error': str(exc)}), 500

        @self.app.route('/alexa-devices/<device_name>/toggle', methods=['POST'])
        def toggle_device(device_name: str):
            """Press a shared IR Power key only for explicitly toggle-only devices."""
            if not self.alexa_device_manager:
                return jsonify({'success': False, 'error': 'Alexa device manager is not available'}), 503
            try:
                success = self.alexa_device_manager.toggle_device(device_name)
                self.audit_log.record('device_toggle', device=device_name, success=success, source='management_api')
                if not success:
                    return jsonify({'success': False, 'error': f"Device '{device_name}' is not toggle-only or failed"}), 400
                return jsonify({'success': True, 'device': device_name, 'command': 'toggle'})
            except Exception as exc:
                logger.error("Error toggling '%s': %s", device_name, exc)
                return jsonify({'success': False, 'error': str(exc)}), 500

        @self.app.route('/alexa-devices/<device_name>/state', methods=['GET'])
        def get_device_state(device_name: str):
            """Return a device state only when the manager can resolve one."""
            if not self.alexa_device_manager:
                return jsonify({'success': False, 'error': 'Alexa device manager is not available'}), 503
            if self.alexa_device_manager.get_device(device_name) is None:
                return jsonify({'success': False, 'error': f"Device '{device_name}' not found"}), 404
            try:
                state = self.alexa_device_manager.get_device_state(device_name)
                if state is None:
                    return jsonify({'success': False, 'error': f"State for '{device_name}' is unavailable"}), 503
                return jsonify({'success': True, 'device': device_name, 'is_on': bool(state)})
            except Exception as exc:
                logger.error("Error reading state for '%s': %s", device_name, exc)
                return jsonify({'success': False, 'error': str(exc)}), 500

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

        if self.notification_manager:
            self._setup_notification_routes()
            logger.info("Notification API routes registered")

        if self.alexa_tts_manager:
            self._setup_tts_routes()
            logger.info("Alexa TTS API routes registered")

        self._setup_automation_routes()
        logger.info("Tuya automation API routes registered")

    def _automation_config_path(self) -> Path:
        return self.project_root / 'config' / 'automations.json'

    @staticmethod
    def _default_automation_config() -> Dict[str, Any]:
        return {'poll_interval_seconds': 5, 'automations': []}

    @staticmethod
    def _validate_automation_config(config: Any) -> Optional[str]:
        if not isinstance(config, dict):
            return 'Automation config must be a JSON object'
        interval = config.get('poll_interval_seconds', 5)
        try:
            if float(interval) <= 0:
                return 'poll_interval_seconds must be greater than zero'
        except (TypeError, ValueError):
            return 'poll_interval_seconds must be a number'
        rules = config.get('automations', [])
        if not isinstance(rules, list):
            return 'automations must be a list'
        for index, rule in enumerate(rules):
            if not isinstance(rule, dict):
                return f'automations[{index}] must be an object'
            if not rule.get('enabled', True):
                continue
            for field in ('device_id', 'datapoint'):
                if not isinstance(rule.get(field), str) or not rule[field].strip():
                    return f'automations[{index}].{field} is required for enabled rules'
            if 'value' not in rule:
                return f'automations[{index}].value is required for enabled rules'
            for action_name, text_key in (('ntfy', 'message'), ('alexa', 'text')):
                action = rule.get(action_name)
                if action is not None:
                    if not isinstance(action, dict):
                        return f'automations[{index}].{action_name} must be an object'
                    if not isinstance(action.get(text_key), str) or not action[text_key].strip():
                        return f'automations[{index}].{action_name}.{text_key} is required'
        return None

    def _setup_automation_routes(self) -> None:
        @self.app.route('/automations', methods=['GET'])
        def get_automations():
            path = self._automation_config_path()
            try:
                if path.exists():
                    with path.open(encoding='utf-8') as handle:
                        config = json.load(handle)
                else:
                    config = self._default_automation_config()
                error = self._validate_automation_config(config)
                if error:
                    return jsonify({'success': False, 'error': error}), 500
                monitor = getattr(self.bridge_ref, 'tuya_event_monitor', None)
                return jsonify({
                    'success': True,
                    'config': config,
                    'monitor': {
                        'running': bool(monitor and monitor._thread and monitor._thread.is_alive()),
                        'rules_loaded': len(monitor.automations) if monitor else 0,
                    },
                })
            except Exception as exc:
                logger.error('Failed to read automation config: %s', exc)
                return jsonify({'success': False, 'error': str(exc)}), 500

        @self.app.route('/automations', methods=['PUT'])
        def update_automations():
            config = request.get_json(silent=True)
            error = self._validate_automation_config(config)
            if error:
                return jsonify({'success': False, 'error': error}), 400
            path = self._automation_config_path()
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                with tempfile.NamedTemporaryFile(
                    mode='w', encoding='utf-8', dir=str(path.parent),
                    prefix='.automations-', suffix='.tmp', delete=False,
                ) as handle:
                    json.dump(config, handle, indent=2, ensure_ascii=False)
                    handle.write('\n')
                    temp_path = Path(handle.name)
                os.replace(temp_path, path)
                monitor = getattr(self.bridge_ref, 'tuya_event_monitor', None)
                if monitor:
                    monitor.reload_config()
                return jsonify({
                    'success': True,
                    'config': config,
                    'message': 'Automation configuration saved and reloaded',
                })
            except Exception as exc:
                try:
                    if 'temp_path' in locals() and temp_path.exists():
                        temp_path.unlink()
                except OSError:
                    pass
                logger.error('Failed to save automation config: %s', exc)
                return jsonify({'success': False, 'error': str(exc)}), 500

    def _register_hue_group_handler(self) -> None:
        """Register (or re-register) the Hue group member handler on the device manager."""
        if not self.alexa_device_manager:
            return
        try:
            self.alexa_device_manager.register_group_member_handler(
                'hue', self._execute_hue_group_member
            )
        except Exception as exc:
            logger.error(f"Failed to register Hue group handler: {exc}")

    def build_connections_snapshot(self) -> Dict[str, Any]:
        """Build the Connections panel payload."""
        lan_ip = self._guess_lan_ipv4()
        hostname = 'raspberrypi.local'
        admin_url_env = os.environ.get('MILUMO_PUBLIC_ADMIN_URL', '').strip()
        admin_url_local = f"http://{hostname}:{self.port}/"
        admin_url_ip = f"http://{lan_ip}:{self.port}/" if lan_ip else None
        # Prefer IP for ntfy click / support links when .local is flaky.
        admin_url = admin_url_env or admin_url_ip or admin_url_local

        hue_reconnect_status = None
        if self.bridge_ref is not None:
            mgr = getattr(self.bridge_ref, 'hue_reconnect_manager', None)
            if mgr is not None and hasattr(mgr, 'get_status'):
                try:
                    hue_reconnect_status = mgr.get_status()
                except Exception as exc:
                    hue_reconnect_status = {'error': str(exc)}

        with self._tts_auth_lock:
            tts_job = dict(self._tts_auth_job)

        network = {
            'lan_ip': lan_ip,
            'hostname': hostname,
            'api_port': self.port,
            'admin_url': admin_url,
            'admin_url_ip': admin_url_ip,
            'admin_url_local': admin_url_local,
            'tts_proxy_url': f"http://{lan_ip}:3001/" if lan_ip else None,
            'hint': (
                'If raspberrypi.local fails on iPhone/Mac, open the LAN IP URL instead.'
            ),
        }

        if build_connection_snapshot is None:
            return {
                'success': False,
                'error': 'connection_health module unavailable',
                'overall': 'error',
                'services': {},
                'issues': [],
                'network': network,
            }

        snap = build_connection_snapshot(
            hue_client=self.hue_client,
            hue_reconnect_status=hue_reconnect_status,
            tuya_client=self.tuya_client,
            alexa_tts_manager=self.alexa_tts_manager,
            alexa_event_gateway=self.alexa_event_gateway,
            alexa_device_manager=self.alexa_device_manager,
            notification_manager=self.notification_manager,
            tts_auth_job=tts_job,
            admin_url=admin_url,
        )
        snap['network'] = network
        # Keep top-level admin_url in sync with preferred link.
        snap['admin_url'] = admin_url

        # Last Alexa “discover devices” request (admin visibility).
        discovery: Dict[str, Any] = {
            'last_at': None,
            'endpoint_count': 0,
            'message': 'Alexa Smart Home bridge unavailable',
        }
        if self.alexa_smarthome_bridge is not None:
            try:
                discovery = self.alexa_smarthome_bridge.get_discovery_status()
            except Exception as exc:
                discovery = {
                    'last_at': None,
                    'endpoint_count': 0,
                    'message': f'Failed to read discovery status: {exc}',
                    'error': str(exc),
                }
        snap['alexa_discovery'] = discovery
        services = snap.setdefault('services', {})
        last_at = discovery.get('last_at')
        endpoint_count = discovery.get('endpoint_count') or 0
        tv_count = discovery.get('tv_count') or 0
        if last_at:
            detail = (
                f"Last Discover {last_at} · returned {endpoint_count} endpoint(s)"
                f" · TV {tv_count} · SWITCH {discovery.get('switch_count') or 0}"
                f" · LIGHT {discovery.get('light_count') or 0}"
            )
            if discovery.get('current_endpoint_count') is not None:
                detail += f" · would advertise {discovery.get('current_endpoint_count')} now"
            state = 'ok'
            ok = True
        else:
            detail = discovery.get('message') or 'No Alexa Discover received yet'
            state = 'unknown'
            ok = False
        services['alexa_discovery'] = {
            'id': 'alexa_discovery',
            'name': 'Alexa Discover devices',
            'state': state,
            'ok': ok,
            'detail': detail,
            'status': discovery,
        }

        recent_notifications: list = []
        notifications_service = services.get('notifications') or {}
        if isinstance(notifications_service.get('recent'), list):
            recent_notifications = notifications_service['recent']
        elif self.notification_manager is not None:
            try:
                recent_notifications = self.notification_manager.recent(limit=30)
            except Exception as exc:
                logger.warning("Failed to load notification history: %s", exc)
        snap['recent_notifications'] = recent_notifications
        return snap

    def attach_connection_health(self, health_service: Any) -> None:
        self.connection_health = health_service

    def set_hue_client(self, hue_client: Any) -> None:
        """
        Hot-wire a Hue client after background reconnect.

        Updates REST routes and the Alexa Smart Home bridge so discovery and
        group members (kind: hue) work without a process restart.
        """
        self.hue_client = hue_client
        if self.alexa_smarthome_bridge is not None:
            self.alexa_smarthome_bridge.hue_client = hue_client
        if hue_client is not None:
            self._register_hue_group_handler()
            logger.info("REST API / Alexa Smart Home Hue client updated after reconnect")
        else:
            logger.warning("REST API Hue client cleared")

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

    def _setup_notification_routes(self) -> None:
        @self.app.route('/notify', methods=['POST'])
        def send_notification():
            if not self.notification_manager:
                return jsonify({
                    'success': False,
                    'error': 'Notification manager is not available'
                }), 503
            if not self.notification_manager.is_enabled():
                return jsonify({
                    'success': False,
                    'error': 'Notifications are not configured. Enable them in config/notifications.json'
                }), 503
            data = request.get_json(silent=True)
            if not data or 'message' not in data:
                return jsonify({
                    'success': False,
                    'error': 'Missing required field: message'
                }), 400
            success = self.notification_manager.send(
                message=data['message'],
                title=data.get('title'),
                priority=data.get('priority'),
                tags=data.get('tags'),
                click_url=data.get('click_url'),
                attach_url=data.get('attach_url'),
                source='management_api',
            )
            return jsonify({
                'success': success,
                'message': 'Notification sent' if success else 'Failed to send notification'
            }), 200 if success else 500

        @self.app.route('/notify/history', methods=['GET'])
        def notification_history():
            """Recent ntfy notifications for the admin panel history card."""
            if not self.notification_manager:
                return jsonify({
                    'success': False,
                    'error': 'Notification manager not available',
                    'notifications': [],
                }), 503
            limit = request.args.get('limit', default=40, type=int)
            notifications = self.notification_manager.recent(limit=limit or 40)
            return jsonify({
                'success': True,
                'count': len(notifications),
                'notifications': notifications,
            })

        @self.app.route('/notify/config', methods=['GET'])
        def get_notification_config():
            if not self.notification_manager:
                return jsonify({
                    'success': False,
                    'error': 'Notification manager is not available'
                }), 503
            return jsonify({
                'success': True,
                'config': self.notification_manager.get_config()
            })

        @self.app.route('/notify/config', methods=['PUT'])
        def update_notification_config():
            if not self.notification_manager:
                return jsonify({
                    'success': False,
                    'error': 'Notification manager is not available'
                }), 503
            data = request.get_json(silent=True)
            if not data:
                return jsonify({'success': False, 'error': 'JSON body required'}), 400
            self.notification_manager.update_config(data)
            return jsonify({'success': True, 'config': self.notification_manager.get_config()})

    def _setup_tts_routes(self) -> None:
        @self.app.route('/alexa/say', methods=['POST'])
        def alexa_say():
            if not self.alexa_tts_manager:
                return jsonify({
                    'success': False,
                    'error': 'Alexa TTS manager is not available'
                }), 503
            if not self.alexa_tts_manager.is_available():
                return jsonify({
                    'success': False,
                    'error': (
                        'Alexa TTS is not configured. Set config/alexa_tts.json and '
                        'run POST /alexa/say/auth once if Amazon cookie is missing.'
                    )
                }), 503
            data = request.get_json(silent=True)
            if not data or 'text' not in data:
                return jsonify({
                    'success': False,
                    'error': 'Missing required field: text'
                }), 400
            success = self.alexa_tts_manager.speak(
                text=data['text'],
                device=data.get('device'),
                language=data.get('language'),
            )
            return jsonify({
                'success': success,
                'message': 'Alexa TTS sent' if success else 'Failed to send TTS'
            }), 200 if success else 500

        @self.app.route('/alexa/say/status', methods=['GET'])
        def alexa_say_status():
            if not self.alexa_tts_manager:
                return jsonify({
                    'success': False,
                    'error': 'Alexa TTS manager is not available'
                }), 503
            return jsonify({
                'success': True,
                'status': self.alexa_tts_manager.get_status()
            })

        @self.app.route('/alexa/say/devices', methods=['GET'])
        def alexa_say_devices():
            """List Echo devices that can receive TTS (uses saved Amazon cookie)."""
            if not self.alexa_tts_manager:
                return jsonify({
                    'success': False,
                    'error': 'Alexa TTS manager is not available',
                    'devices': [],
                }), 503
            if not self.alexa_tts_manager.is_available():
                return jsonify({
                    'success': False,
                    'error': 'Alexa TTS is not available (enable config + cookie)',
                    'devices': [],
                }), 503
            result = self.alexa_tts_manager.list_devices()
            status = 200 if result.get('success') else 500
            return jsonify(result), status

        @self.app.route('/alexa/say/config', methods=['GET'])
        def alexa_say_config_get():
            if not self.alexa_tts_manager:
                return jsonify({
                    'success': False,
                    'error': 'Alexa TTS manager is not available'
                }), 503
            return jsonify({
                'success': True,
                'config': self.alexa_tts_manager.get_config()
            })

        @self.app.route('/alexa/say/config', methods=['PUT'])
        def alexa_say_config_put():
            if not self.alexa_tts_manager:
                return jsonify({
                    'success': False,
                    'error': 'Alexa TTS manager is not available'
                }), 503
            data = request.get_json(silent=True) or {}
            self.alexa_tts_manager.update_config(data)
            return jsonify({
                'success': True,
                'config': self.alexa_tts_manager.get_config()
            })

        @self.app.route('/alexa/say/auth', methods=['POST'])
        def alexa_say_auth():
            """One-time Amazon login to create/refresh the TTS cookie.

            Body (optional):
              { "proxy": true, "timeout": 300, "async": true, "proxy_ip": "..." }

            When proxy is true (default), speak.js starts a local browser proxy
            (default http://<pi-lan-ip>:3001/). Open that URL, finish Amazon login
            including 2FA, then the cookie is saved for headless TTS.

            async=true (recommended for the admin UI) returns immediately with
            proxy_url; poll GET /alexa/say/auth/status until finished.
            """
            if not self.alexa_tts_manager:
                return jsonify({
                    'success': False,
                    'error': 'Alexa TTS manager is not available'
                }), 503
            data = request.get_json(silent=True) or {}
            proxy = data.get('proxy', True)
            timeout = int(data.get('timeout', 300))
            proxy_port = int(data.get('proxy_port', data.get('proxyPort', 3001)))
            async_mode = bool(data.get('async', True))
            # Prefer LAN IPv4 over .local hostnames (broken on many phones).
            proxy_ip = self._resolve_tts_proxy_ip(
                data.get('proxy_ip') or data.get('proxyOwnIp')
            ) if proxy else None
            proxy_url = f"http://{proxy_ip}:{proxy_port}/" if proxy and proxy_ip else None

            if not async_mode:
                result = self.alexa_tts_manager.authenticate(
                    proxy=bool(proxy),
                    timeout=timeout,
                    proxy_ip=proxy_ip,
                    proxy_port=proxy_port,
                )
                status = 200 if result.get('success') else 500
                if proxy_url and 'proxy_url' not in result:
                    result = dict(result)
                    result['proxy_url'] = proxy_url
                return jsonify(result), status

            with self._tts_auth_lock:
                if self._tts_auth_job.get('state') == 'running':
                    return jsonify({
                        'success': True,
                        'started': False,
                        'message': 'Authentication already in progress',
                        'job': dict(self._tts_auth_job),
                    }), 202

                import time as _time
                self._tts_auth_job = {
                    'state': 'running',
                    'proxy_url': proxy_url,
                    'proxy_ip': proxy_ip,
                    'proxy_port': proxy_port,
                    'started_at': _time.time(),
                    'finished_at': None,
                    'success': None,
                    'error': None,
                    'result': None,
                    'guide': [
                        f'Open {proxy_url} on a device on the same Wi‑Fi',
                        'Sign in to Amazon and complete 2FA if asked',
                        'Wait here until status becomes success',
                        'Then run Test TTS from the Connections panel',
                    ],
                }

            def _run_auth() -> None:
                import time as _time
                try:
                    result = self.alexa_tts_manager.authenticate(
                        proxy=bool(proxy),
                        timeout=timeout,
                        proxy_ip=proxy_ip,
                        proxy_port=proxy_port,
                    )
                    with self._tts_auth_lock:
                        self._tts_auth_job.update({
                            'state': 'success' if result.get('success') else 'failed',
                            'success': bool(result.get('success')),
                            'error': result.get('error'),
                            'result': result,
                            'finished_at': _time.time(),
                            'proxy_url': proxy_url,
                        })
                except Exception as exc:
                    with self._tts_auth_lock:
                        self._tts_auth_job.update({
                            'state': 'failed',
                            'success': False,
                            'error': str(exc),
                            'finished_at': _time.time(),
                        })

            threading.Thread(target=_run_auth, name='alexa-tts-auth', daemon=True).start()
            return jsonify({
                'success': True,
                'started': True,
                'message': (
                    f'Browser login proxy starting. Open {proxy_url} and finish Amazon login.'
                    if proxy_url else 'Authentication started.'
                ),
                'job': dict(self._tts_auth_job),
            }), 202

        @self.app.route('/alexa/say/auth/status', methods=['GET'])
        def alexa_say_auth_status():
            with self._tts_auth_lock:
                job = dict(self._tts_auth_job)
            return jsonify({'success': True, 'job': job})

        @self.app.route('/connections', methods=['GET'])
        def connections_status():
            """Unified connection health for the admin Connections panel."""
            snap = self.build_connections_snapshot()
            if self.connection_health is not None:
                snap['watchdog'] = self.connection_health.get_watchdog_status()
            return jsonify(snap)

        @self.app.route('/connections/check', methods=['POST'])
        def connections_check():
            """Force a health check and send ntfy alerts for open issues."""
            if self.connection_health is None:
                snap = self.build_connections_snapshot()
                return jsonify({**snap, 'notified': False, 'message': 'Watchdog not running'})
            snap = self.connection_health.check_and_notify()
            snap['watchdog'] = self.connection_health.get_watchdog_status()
            snap['notified'] = True
            return jsonify(snap)

    def _setup_additional_routes(self):
        """Setup additional API routes for MP3, status, yt-dlp resolver."""


        # ---- Tampermonkey userscripts (secret path token; no Bearer header) ----
        @self.app.route('/tm/<token>/', methods=['GET'])
        @self.app.route('/tm/<token>', methods=['GET'])
        def tm_scripts_index(token):
            """List published userscripts (requires path token)."""
            if not self.tm_scripts_token:
                return jsonify({
                    'success': False,
                    'error': 'Tampermonkey userscript publishing is not configured (TM_SCRIPTS_TOKEN)',
                }), 503
            if not self._tm_token_ok(token):
                return jsonify({'success': False, 'error': 'Not found'}), 404

            scripts = self._tm_list_scripts()
            items = [
                {
                    'name': name,
                    'url': self._tm_script_public_url(token, name),
                }
                for name in scripts
            ]
            return jsonify({
                'success': True,
                'count': len(items),
                'scripts': items,
                'export_zip': f"{self._tm_public_origin()}/tm/{token}/export.zip",
                'note': (
                    'Open a script raw URL in Chrome to install, or download export.zip '
                    'and use Tampermonkey → Utilities → Import from file.'
                ),
            })

        @self.app.route('/tm/<token>/scripts/<path:filename>', methods=['GET'])
        def tm_serve_script(token, filename):
            """Serve one .user.js with @downloadURL/@updateURL rewritten to this host."""
            if not self.tm_scripts_token:
                return jsonify({
                    'success': False,
                    'error': 'Tampermonkey userscript publishing is not configured',
                }), 503
            if not self._tm_token_ok(token):
                return jsonify({'success': False, 'error': 'Not found'}), 404

            # Reject anything that looks like a path (we only publish flat basenames).
            if '/' in filename or '\\' in filename or '..' in filename:
                return jsonify({'success': False, 'error': 'Invalid script name'}), 400
            filename = Path(filename).name
            content, err = self._tm_read_rewritten_script(token, filename)
            if err:
                status = 400 if err.startswith('Invalid') else 404
                return jsonify({'success': False, 'error': err}), status

            return Response(
                content,
                mimetype='text/javascript; charset=utf-8',
                headers={
                    'Cache-Control': 'no-cache',
                    'X-Content-Type-Options': 'nosniff',
                },
            )

        @self.app.route('/tm/<token>/export.zip', methods=['GET'])
        def tm_export_zip(token):
            """Zip of all scripts with Pi update URLs — import in Tampermonkey."""
            if not self.tm_scripts_token:
                return jsonify({
                    'success': False,
                    'error': 'Tampermonkey userscript publishing is not configured',
                }), 503
            if not self._tm_token_ok(token):
                return jsonify({'success': False, 'error': 'Not found'}), 404

            if not self._tm_list_scripts():
                return jsonify({
                    'success': False,
                    'error': 'No userscripts found on this server',
                    'dir': str(self.tm_scripts_dir),
                }), 404

            data = self._tm_build_import_zip(token)
            return Response(
                data,
                mimetype='application/zip',
                headers={
                    'Content-Disposition': 'attachment; filename="tampermonkey-import.zip"',
                    'Cache-Control': 'no-cache',
                },
            )


        @self.app.route('/mercadolibre/callback', methods=['GET'])
        def mercadolibre_callback():
            """Receive the Mercado Libre OAuth redirect from the public tunnel.

            Token exchange is intentionally handled by the Mercado Libre
            integration layer, once its client credentials and state storage
            are configured. Never return the authorization code in the HTTP
            response or logs.
            """
            error = (request.args.get('error') or '').strip()
            if error:
                logger.warning("Mercado Libre OAuth callback returned an error: %s", error)
                return jsonify({
                    'success': False,
                    'provider': 'mercadolibre',
                    'error': 'Mercado Libre authorization was denied',
                }), 400

            code = (request.args.get('code') or '').strip()
            if not code:
                return jsonify({
                    'success': False,
                    'provider': 'mercadolibre',
                    'error': 'Missing authorization response',
                }), 400

            logger.info("Mercado Libre OAuth callback received an authorization code")
            return jsonify({
                'success': True,
                'provider': 'mercadolibre',
                'message': 'Mercado Libre authorization callback received',
            })

        @self.app.route('/mercadolibre/notifications', methods=['POST'])
        def mercadolibre_notifications():
            """Acknowledge Mercado Libre webhook notifications quickly.

            Mercado Libre requires a public HTTPS endpoint that returns HTTP
            200 promptly. The payload is intentionally not echoed back or
            logged because it can contain order, user, and payment metadata.
            Resource synchronization can be added behind this acknowledgement.
            """
            payload = request.get_json(silent=True)
            if not isinstance(payload, dict):
                payload = {}
            logger.info(
                "Mercado Libre notification received: topic=%s resource_present=%s",
                payload.get('topic', 'unknown'),
                bool(payload.get('resource')),
            )
            return jsonify({'success': True}), 200

        @self.app.route('/diagnostics', methods=['GET'])
        def diagnostics():
            devices = self.alexa_device_manager.get_devices() if self.alexa_device_manager else []
            device_health = {
                device.name: self.alexa_device_manager.get_device_health(device.name)
                for device in devices
            } if self.alexa_device_manager else {}
            discovery = (
                self.alexa_smarthome_bridge.get_discovery_status()
                if self.alexa_smarthome_bridge is not None
                else None
            )
            return jsonify({
                'success': True,
                'management_token_configured': bool(self.management_token),
                'tm_scripts_configured': bool(self.tm_scripts_token),
                'tm_scripts_count': len(self._tm_list_scripts()) if self.tm_scripts_token else 0,
                'api_host': self.host,
                'devices': device_health,
                'hue_available': bool(self.hue_client),
                'alexa_discovery': discovery,
            })

        @self.app.route('/audit-log', methods=['GET'])
        def audit_log():
            limit = request.args.get('limit', default=100, type=int)
            event = request.args.get('event', type=str)
            events = self.audit_log.recent(limit)
            if event:
                events = [item for item in events if item.get('event') == event]
            return jsonify({'success': True, 'events': events})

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

    def _execute_alexa_say_command(self, device_name: str, _command: str, config: Dict[str, Any]) -> bool:
        """Execute an Alexa TTS say command through the TTS manager."""
        message = str(config.get('message', ''))
        if not message.strip():
            logger.info("Alexa say command '%s' is a no-op (empty message)", device_name)
            return True
        if not self.alexa_tts_manager or not self.alexa_tts_manager.is_available():
            logger.error("Alexa say command '%s' requested but TTS manager is unavailable", device_name)
            return False
        device = config.get('device', '') or None
        language = config.get('language') or None
        method = "announcement" if device == "everyone" else None
        if method:
            device = None
        logger.info("Alexa say command: '%s' message='%s' device=%s method=%s",
                     device_name, message, device or '(default)', method or 'speak')
        return bool(self.alexa_tts_manager.speak(text=message, device=device, language=language, method=method))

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
