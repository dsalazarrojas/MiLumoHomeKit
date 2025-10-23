"""
REST API Server for MiLumoHomeKit
Provides HTTP endpoints for managing Alexa devices and MP3 files.
"""

import logging
import os
import threading
import json
from typing import Optional, Dict, Any
from pathlib import Path
import tempfile
import mimetypes

from flask import Flask, request, jsonify, send_file
from werkzeug.utils import secure_filename
from werkzeug.exceptions import BadRequest, NotFound, InternalServerError

logger = logging.getLogger(__name__)

class RestAPIServer:
    """REST API server for device and file management."""
    
    def __init__(self, alexa_device_manager, port: int = 8080, host: str = '127.0.0.1'):
        """
        Initialize the REST API server.
        
        Args:
            alexa_device_manager: AlexaDeviceManager instance
            port: Server port
            host: Server host
        """
        self.alexa_device_manager = alexa_device_manager
        self.port = port
        self.host = host
        self.app = Flask(__name__)
        self.server_thread = None
        self.running = False
        
        # Configure Flask
        self.app.config['MAX_CONTENT_LENGTH'] = 50 * 1024 * 1024  # 50MB max file size
        
        # Setup routes
        self._setup_routes()
        
        logger.info(f"REST API server initialized on {host}:{port}")
    
    def _setup_routes(self):
        """Setup all API routes."""
        
        # Health check
        @self.app.route('/health', methods=['GET'])
        def health_check():
            """Health check endpoint."""
            return jsonify({
                'status': 'healthy',
                'service': 'MiLumoHomeKit REST API',
                'version': '2.0.0'
            })
        
        # Device management endpoints
        @self.app.route('/alexa-devices', methods=['GET'])
        def get_alexa_devices():
            """Get all Alexa devices."""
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
            try:
                data = request.get_json()
                if not data:
                    raise BadRequest("JSON data required")
                
                # Validate required fields
                required_fields = ['name', 'type', 'commands']
                for field in required_fields:
                    if field not in data:
                        raise BadRequest(f"Missing required field: {field}")
                
                # Add device
                success = self.alexa_device_manager.add_device(
                    name=data['name'],
                    device_type=data['type'],
                    commands=data['commands']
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
            try:
                data = request.get_json()
                if not data:
                    raise BadRequest("JSON data required")
                
                # Update device
                success = self.alexa_device_manager.update_device(
                    name=device_name,
                    device_type=data.get('type'),
                    commands=data.get('commands')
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
        
        # MP3 file management endpoints
        @self.app.route('/mp3-files', methods=['GET'])
        def get_mp3_files():
            """Get list of MP3 files."""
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
        @self.app.route('/status', methods=['GET'])
        def get_system_status():
            """Get system status."""
            try:
                device_status = self.alexa_device_manager.get_status()
                
                return jsonify({
                    'success': True,
                    'status': {
                        'service': 'MiLumoHomeKit',
                        'version': '2.0.0',
                        'alexa_devices': device_status,
                        'api_server': {
                            'host': self.host,
                            'port': self.port,
                            'running': self.running
                        }
                    }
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