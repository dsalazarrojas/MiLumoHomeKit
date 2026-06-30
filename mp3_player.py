"""
MP3 Player for MiLumoHomeKit
Handles audio playback for Alexa voice commands using omxplayer on Raspberry Pi.
"""

import os
import logging
import subprocess
import threading
import time
import queue
import shutil
from typing import Optional, Dict, Any
from pathlib import Path

logger = logging.getLogger(__name__)

class MP3Player:
    """Manages MP3 playback for voice commands."""
    
    def __init__(self, audio_config: Optional[Dict[str, Any]] = None):
        """
        Initialize the MP3 player.
        
        Args:
            audio_config: Audio configuration dictionary
        """
        self.audio_config = audio_config or {}
        self.command_queue = queue.Queue()
        self.is_playing = False
        self.current_process = None
        self.player_thread = None
        self.stop_requested = False
        
        # Configuration
        # basic audio settings
        self.volume_level = self.audio_config.get('volume_level', 80)
        self.timeout_seconds = self.audio_config.get('timeout_seconds', 30)
        self.output_device = self.audio_config.get('output_device', 'usb')

        # WAV conversion and player priority
        self.wav_sample_rate = int(self.audio_config.get('wav_sample_rate', 8000))
        self.wav_channels = int(self.audio_config.get('wav_channels', 1))
        self.wav_bit_depth = int(self.audio_config.get('wav_bit_depth', 16))
        # ALSA device identifier for aplay (optional, e.g. "plughw:1,0" or pipewire name)
        self.alsa_device = self.audio_config.get('alsa_device', None)
        # player priority - place 'aplay_wav' first for fastest playback when WAV exists
        self.player_priority = self.audio_config.get('player_priority', ['aplay_wav', 'mpv', 'omxplayer', 'afplay', 'mock'])
        
        # Setup audio environment variables for mpv
        self._setup_audio_environment()
        
        # Check for omxplayer availability
        self._check_omxplayer()
        
        # Start the player thread
        self._start_player_thread()
        
        logger.info(f"MP3Player initialized - Volume: {self.volume_level}%, Timeout: {self.timeout_seconds}s, Output: {self.output_device}")
    
    def _setup_audio_environment(self) -> None:
        """
        Setup audio environment variables required for mpv playback.
        This ensures mpv can access PulseAudio/PipeWire properly.
        """
        required_audio_vars = {
            'XDG_RUNTIME_DIR': '/run/user/{uid}',
            'PULSE_RUNTIME_PATH': '/run/user/{uid}/pulse',
            'PIPEWIRE_RUNTIME_DIR': '/run/user/{uid}'
        }
        
        user_id = os.getuid()
        set_vars = []
        
        for var_name, expected_pattern in required_audio_vars.items():
            expected_value = expected_pattern.format(uid=user_id)
            current_value = os.environ.get(var_name)
            
            if not current_value:
                # Set the environment variable for this process
                os.environ[var_name] = expected_value
                set_vars.append(f"{var_name}={expected_value}")
                logger.info(f"🔧 MP3 Player: Registered audio environment variable: {var_name}={expected_value}")
            elif current_value != expected_value:
                logger.warning(f"⚠️  MP3 Player: Audio environment variable mismatch: {var_name}='{current_value}' (expected: '{expected_value}')")
        
        if set_vars:
            logger.info(f"🔧 MP3 Player: Registered {len(set_vars)} audio environment variables for mpv")
        else:
            logger.info("✅ MP3 Player: Audio environment variables already configured")
        
        # Log current audio environment for debugging
        audio_env_vars = ['XDG_RUNTIME_DIR', 'PULSE_RUNTIME_PATH', 'PIPEWIRE_RUNTIME_DIR', 'PULSE_RUNTIME_PATH']
        logger.debug("🔊 MP3 Player: Current audio environment:")
        for var in audio_env_vars:
            value = os.environ.get(var, 'NOT SET')
            logger.debug(f"  {var}={value}")

    def _get_wav_path(self, file_path: str) -> str:
        """
        Return the expected WAV path for a given source file. Uses a stable,
        non-destructive suffix so we can check/create the preconverted file
        next to the original without changing configs.
        """
        p = Path(file_path)
        # Use a clear, non-conflicting name for the optimized WAV
        # e.g. angel_on.mp3 -> angel_on.wavOptimizedForPi.wav
        wav_name = f"{p.stem}.wavOptimizedForPi.wav"
        return str(p.with_name(wav_name))

    def _ensure_wav(self, file_path: str) -> str:
        """
        Ensure there is a WAV in the optimized format available for playback.
        If the source is already a matching WAV, return it. If not and ffmpeg
        is available, create a 8kHz mono 16-bit WAV alongside the original and
        return its path. If conversion isn't possible, return the original file_path.
        """
        # If the source is already a WAV file, prefer it (avoid reconverting)
        p = Path(file_path)
        if p.suffix.lower() == '.wav':
            return file_path

        wav_path = self._get_wav_path(file_path)
        if os.path.exists(wav_path):
            return wav_path

        # If ffmpeg isn't available, don't attempt conversion
        if shutil.which('ffmpeg') is None:
            logger.debug("ffmpeg not found; will play original file")
            return file_path

        # Prepare lock and temp paths for safe concurrent conversion
        lock_path = wav_path + '.lock'
        tmp_path = wav_path + f'.tmp.{os.getpid()}'

        # Helper to read PID from lockfile
        def _read_lock_pid(path: str) -> int:
            try:
                with open(path, 'r') as fh:
                    content = fh.read().strip()
                    return int(content) if content.isdigit() else 0
            except Exception:
                return 0

        # Try to acquire lock using O_EXCL create, if exists wait for owner to finish
        lock_acquired = False
        wait_start = time.time()
        wait_timeout = 30  # seconds

        while True:
            try:
                # Create lock file atomically
                fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                try:
                    os.write(fd, str(os.getpid()).encode())
                finally:
                    os.close(fd)
                lock_acquired = True
                break
            except FileExistsError:
                # Lockfile exists - check if target was created while waiting
                if os.path.exists(wav_path):
                    return wav_path

                # If lockfile is stale (PID not running), remove it and retry
                lock_pid = _read_lock_pid(lock_path)
                if lock_pid:
                    try:
                        os.kill(lock_pid, 0)
                        # owner is still running; wait a bit and retry
                    except OSError:
                        # stale lock - remove and retry
                        try:
                            os.remove(lock_path)
                            logger.debug(f"Removed stale lockfile: {lock_path}")
                        except Exception:
                            pass
                else:
                    # content unreadable - remove and retry
                    try:
                        os.remove(lock_path)
                    except Exception:
                        pass

                if time.time() - wait_start > wait_timeout:
                    logger.warning(f"Timeout waiting for conversion lock: {lock_path}")
                    break

                time.sleep(0.2)
                continue
            except Exception as e:
                logger.warning(f"Unexpected error when acquiring lock {lock_path}: {e}")
                break

        # If we own the lock, perform conversion and atomically rename
        if lock_acquired:
            try:
                logger.info(f"Converting audio to optimized WAV: {wav_path}")
                ffmpeg_cmd = [
                    'ffmpeg', '-y', '-i', file_path,
                    '-ar', str(self.wav_sample_rate),
                    '-ac', str(self.wav_channels),
                    '-acodec', 'pcm_s16le',
                    tmp_path
                ]
                result = subprocess.run(ffmpeg_cmd, capture_output=True, text=True, timeout=60)
                if result.returncode == 0 and os.path.exists(tmp_path):
                    try:
                        # Atomic replace
                        os.replace(tmp_path, wav_path)
                        logger.info(f"WAV conversion completed: {wav_path}")
                        return wav_path
                    except Exception as e:
                        logger.warning(f"Failed to atomically move tmp to final WAV: {e}")
                        try:
                            if os.path.exists(tmp_path):
                                os.remove(tmp_path)
                        except Exception:
                            pass
                        return file_path
                else:
                    stderr = (result.stderr or '').strip()
                    logger.warning(f"ffmpeg failed to convert {file_path} -> {wav_path}: {stderr}")
                    try:
                        if os.path.exists(tmp_path):
                            os.remove(tmp_path)
                    except Exception:
                        pass
                    return file_path
            except Exception as e:
                logger.warning(f"Exception while converting audio: {e}")
                try:
                    if os.path.exists(tmp_path):
                        os.remove(tmp_path)
                except Exception:
                    pass
                return file_path
            finally:
                # Release lock
                try:
                    if os.path.exists(lock_path):
                        os.remove(lock_path)
                except Exception:
                    pass

        # If we couldn't acquire lock within timeout, fallback to original
        return file_path
    
    def _check_omxplayer(self) -> bool:
        """
        Check if omxplayer is available on the system.
        
        Returns:
            True if omxplayer is available, False otherwise
        """
        try:
            result = subprocess.run(['which', 'omxplayer'], 
                                  capture_output=True, text=True, timeout=5)
            if result.returncode == 0:
                logger.info(f"omxplayer found at: {result.stdout.strip()}")
                return True
            else:
                logger.warning("omxplayer not found. Audio playback may not work.")
                logger.warning("Install with: sudo apt-get install omxplayer")
                return False
        except Exception as e:
            logger.error(f"Error checking for omxplayer: {e}")
            return False
    
    def _start_player_thread(self) -> None:
        """Start the background thread for processing audio commands."""
        self.player_thread = threading.Thread(target=self._player_worker, daemon=True)
        self.player_thread.start()
        logger.debug("MP3 player thread started")
    
    def _player_worker(self) -> None:
        """Background worker thread that processes the command queue."""
        logger.debug("MP3 player worker thread started")
        
        while not self.stop_requested:
            try:
                # Wait for commands with timeout to allow periodic checks
                command_data = self.command_queue.get(timeout=1)
                
                if command_data is None:  # Shutdown signal
                    break
                
                file_path, volume = command_data
                self._play_mp3_blocking(file_path, volume)
                self.command_queue.task_done()
                
            except queue.Empty:
                continue
            except Exception as e:
                logger.error(f"Error in player worker: {e}")
                self.is_playing = False
        
        logger.debug("MP3 player worker thread stopped")
    
    def play_mp3(self, file_path: str, volume: Optional[int] = None) -> bool:
        """
        Queue an MP3 file for playback.
        
        Args:
            file_path: Path to the MP3 file
            volume: Volume level (0-100), uses default if None
            
        Returns:
            True if queued successfully, False otherwise
        """
        try:
            # Validate file exists
            if not os.path.exists(file_path):
                logger.error(f"🚫 MP3 Player: Audio file not found: {file_path}")
                return False
            
            # Use default volume if not specified
            if volume is None:
                volume = self.volume_level
            
            # Clamp volume to valid range
            volume = max(0, min(100, volume))
            
            # Queue the command
            self.command_queue.put((file_path, volume))
            logger.info(f"🎵 MP3 Player: Queued audio file for playback: {file_path} (volume: {volume}%)")
            
            return True
            
        except Exception as e:
            logger.error(f"Error queueing MP3 playback: {e}")
            return False
    
    def _play_mp3_blocking(self, file_path: str, volume: int) -> bool:
        """
        Play an MP3 file synchronously (blocking call).
        
        Args:
            file_path: Path to the MP3 file
            volume: Volume level (0-100)
            
        Returns:
            True if played successfully, False otherwise
        """
        try:
            self.is_playing = True
            logger.info(f"🔊 MP3 Player: Starting playback of: {file_path}")
            
            # Ensure optimized WAV is used when possible (fastest path)
            play_path = self._ensure_wav(file_path)

            # Build audio player command
            cmd = self._build_audio_command(play_path, volume)
            logger.info(f"🎛️ MP3 Player: Audio command: {' '.join(cmd)}")
            
            # Log audio environment for debugging
            audio_env_debug = []
            for var in ['XDG_RUNTIME_DIR', 'PULSE_RUNTIME_PATH', 'PIPEWIRE_RUNTIME_DIR']:
                value = os.environ.get(var, 'NOT_SET')
                audio_env_debug.append(f"{var}={value}")
            logger.debug(f"🔊 MP3 Player: Audio environment: {', '.join(audio_env_debug)}")
            
            # Start the process with current environment (including audio vars)
            self.current_process = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
                env=os.environ.copy()  # Pass environment with audio variables
            )
            
            # Wait for completion with timeout
            try:
                return_code = self.current_process.wait(timeout=self.timeout_seconds)
                
                if return_code == 0:
                    logger.info(f"✅ MP3 Player: Successfully played: {file_path}")
                    return True
                else:
                    logger.error(f"❌ MP3 Player: Audio player returned error code {return_code} for: {file_path}")
                    return False
                    
            except subprocess.TimeoutExpired:
                logger.warning(f"⏰ MP3 Player: Playback timed out after {self.timeout_seconds}s: {file_path}")
                self._stop_current_playback()
                return False
                
        except Exception as e:
            logger.error(f"Error playing MP3 {file_path}: {e}")
            return False
        finally:
            self.is_playing = False
            self.current_process = None
    
    def _build_audio_command(self, file_path: str, volume: int) -> list:
        """
        Build the audio player command with appropriate options.
        
        Args:
            file_path: Path to the audio file
            volume: Volume level (0-100)
            
        Returns:
            List of command arguments
        """
        # Prefer very fast playback path when an 8kHz WAV and aplay exist
        try:
            is_wav = str(file_path).lower().endswith('.wav')
            if 'aplay_wav' in self.player_priority and is_wav and shutil.which('aplay'):
                return self._build_aplay_command(file_path, volume)

            # Fallback to configured priority list
            # Check for mpv
            if 'mpv' in self.player_priority and shutil.which('mpv'):
                return self._build_mpv_command(file_path, volume)

            # Check for omxplayer
            if 'omxplayer' in self.player_priority and shutil.which('omxplayer'):
                return self._build_omxplayer_command(file_path, volume)

            # Check for afplay (macOS)
            if 'afplay' in self.player_priority and shutil.which('afplay'):
                return self._build_afplay_command(file_path, volume)

        except Exception:
            pass

        # Fallback: try mpv command structure even if which checks failed
        return self._build_mpv_command(file_path, volume)

    def _build_aplay_command(self, file_path: str, volume: int) -> list:
        """Build an aplay command for small PCM WAV files (no software decoding)."""
        cmd = ['aplay', '-q', '-f', 'S16_LE', '-r', str(self.wav_sample_rate), '-c', str(self.wav_channels)]
        if self.alsa_device:
            # Let user supply an ALSA device like plughw:1,0
            cmd.extend(['-D', str(self.alsa_device)])

        # aplay doesn't support volume directly; rely on system volume.
        # If amixer exists, we could set the PCM before playback (careful: global change).
        cmd.append(file_path)

        logger.debug(f"aplay command: {' '.join(cmd)}")
        return cmd
    
    def _build_omxplayer_command(self, file_path: str, volume: int) -> list:
        """Build omxplayer command for Raspberry Pi."""
        cmd = ['omxplayer']
        
        # Output device selection
        if self.output_device == 'bluetooth':
            cmd.extend(['-o', 'alsa'])  # Use ALSA for Bluetooth
        elif self.output_device == 'hdmi':
            cmd.extend(['-o', 'hdmi'])
        elif self.output_device == 'local':
            cmd.extend(['-o', 'local'])
        else:
            cmd.extend(['-o', 'alsa'])  # Default to ALSA
        
        # Volume control (omxplayer uses millibel, convert from percentage)
        if volume <= 0:
            millibel = -6000
        else:
            millibel = int(-4000 + (volume - 1) * (4000 / 99))
        
        cmd.extend(['--vol', str(millibel)])
        cmd.append('--no-osd')
        cmd.append(file_path)
        
        logger.debug(f"omxplayer command: {' '.join(cmd)}")
        return cmd
    
    def _build_mpv_command(self, file_path: str, volume: int) -> list:
        """Build mpv command for modern audio playback with Bluetooth support."""
        cmd = ['mpv']
        
        # Audio-only playback
        cmd.extend(['--no-video', '--really-quiet'])
        
        # Use USB audio device directly (AB13X Headset Adapter)
        # This bypasses Bluetooth detection and uses the reliable USB device
        usb_audio_device = 'pipewire/alsa_output.usb-Generic_AB13X_USB_Audio_20210926172016-00.analog-stereo'
        cmd.extend([f'--audio-device={usb_audio_device}'])
        logger.info(f"🔊 MP3 Player: Using USB audio device: {usb_audio_device}")
        
        # Volume control (mpv uses 0-100 percentage, but we need to account for pre-set volume)
        # Since we set the system volume to 280%, we can use lower mpv volume
        mpv_volume = min(100, volume)
        cmd.extend(['--volume=' + str(mpv_volume)])
        
        cmd.append(file_path)
        
        logger.debug(f"mpv command: {' '.join(cmd)}")
        return cmd
    
    def _build_afplay_command(self, file_path: str, volume: int) -> list:
        """Build afplay command for macOS."""
        cmd = ['afplay']
        
        # afplay has simpler volume control (0.0 to 1.0)
        volume_decimal = volume / 100.0
        cmd.extend(['-v', str(volume_decimal)])
        cmd.append(file_path)
        
        logger.debug(f"afplay command: {' '.join(cmd)}")
        return cmd
    
    def _stop_current_playback(self) -> None:
        """Stop the current playback if running."""
        if self.current_process and self.current_process.poll() is None:
            try:
                self.current_process.terminate()
                time.sleep(0.1)
                if self.current_process.poll() is None:
                    self.current_process.kill()
                logger.debug("Stopped current MP3 playback")
            except Exception as e:
                logger.error(f"Error stopping playback: {e}")
    
    def stop_all_playback(self) -> None:
        """Stop all current and queued playback."""
        logger.info("Stopping all MP3 playback")
        
        # Clear the queue
        while not self.command_queue.empty():
            try:
                self.command_queue.get_nowait()
                self.command_queue.task_done()
            except queue.Empty:
                break
        
        # Stop current playback
        self._stop_current_playback()
        
        self.is_playing = False
    
    def get_queue_size(self) -> int:
        """
        Get the number of commands in the queue.
        
        Returns:
            Number of queued commands
        """
        return self.command_queue.qsize()
    
    def is_busy(self) -> bool:
        """
        Check if the player is currently playing or has queued commands.
        
        Returns:
            True if busy, False if idle
        """
        return self.is_playing or not self.command_queue.empty()
    
    def get_status(self) -> Dict[str, Any]:
        """
        Get the current status of the MP3 player.
        
        Returns:
            Dictionary containing status information
        """
        return {
            'is_playing': self.is_playing,
            'queue_size': self.get_queue_size(),
            'is_busy': self.is_busy(),
            'volume_level': self.volume_level,
            'output_device': self.output_device,
            'timeout_seconds': self.timeout_seconds
        }
    
    def shutdown(self) -> None:
        """Shutdown the MP3 player and cleanup resources."""
        logger.info("Shutting down MP3 player")
        
        self.stop_requested = True
        self.stop_all_playback()
        
        # Signal the worker thread to stop
        self.command_queue.put(None)
        
        # Wait for worker thread to finish
        if self.player_thread and self.player_thread.is_alive():
            self.player_thread.join(timeout=2)
        
        logger.info("MP3 player shutdown complete")

class MockMP3Player(MP3Player):
    """Mock MP3 player for testing when omxplayer is not available."""
    
    def __init__(self, audio_config: Optional[Dict[str, Any]] = None):
        """Initialize mock player."""
        self.audio_config = audio_config or {}
        self.volume_level = self.audio_config.get('volume_level', 80)
        self.timeout_seconds = self.audio_config.get('timeout_seconds', 30)
        self.output_device = self.audio_config.get('output_device', 'usb')
        self.is_playing = False
        self.command_queue = queue.Queue()
        
        logger.info("MockMP3Player initialized (omxplayer not available)")
    
    def _check_omxplayer(self) -> bool:
        """Mock check always returns False."""
        return False
    
    def _start_player_thread(self) -> None:
        """Mock thread start."""
        pass
    
    def play_mp3(self, file_path: str, volume: Optional[int] = None) -> bool:
        """Mock MP3 playback."""
        if not os.path.exists(file_path):
            logger.error(f"MP3 file not found: {file_path}")
            return False
        
        volume = volume or self.volume_level
        logger.info(f"MOCK: Playing MP3: {file_path} (volume: {volume}%)")
        return True
    
    def stop_all_playback(self) -> None:
        """Mock stop."""
        logger.info("MOCK: Stopping all MP3 playback")
        self.is_playing = False
    
    def get_queue_size(self) -> int:
        """Mock queue size."""
        return 0
    
    def is_busy(self) -> bool:
        """Mock busy state."""
        return False
    
    def shutdown(self) -> None:
        """Mock shutdown."""
        logger.info("MOCK: MP3 player shutdown")

def create_mp3_player(audio_config: Optional[Dict[str, Any]] = None, force_mock: bool = False) -> MP3Player:
    """
    Factory function to create an appropriate MP3 player instance.
    
    Args:
        audio_config: Audio configuration dictionary
        force_mock: Force use of mock player for testing
        
    Returns:
        MP3Player instance (real or mock)
    """
    if force_mock:
        return MockMP3Player(audio_config)
    
    # Check if we're on a system that has audio players
    try:
        # Try mpv first (best for Bluetooth on Pi)
        result = subprocess.run(['which', 'mpv'], 
                              capture_output=True, text=True, timeout=5)
        if result.returncode == 0:
            return MP3Player(audio_config)
        
        # Try omxplayer (Raspberry Pi with ALSA)
        result = subprocess.run(['which', 'omxplayer'], 
                              capture_output=True, text=True, timeout=5)
        if result.returncode == 0:
            return MP3Player(audio_config)
        
        # Try afplay (macOS)
        result = subprocess.run(['which', 'afplay'], 
                              capture_output=True, text=True, timeout=5)
        if result.returncode == 0:
            return MP3Player(audio_config)
        
        logger.warning("No audio players (mpv, omxplayer, afplay) found, using mock player")
        return MockMP3Player(audio_config)
    except Exception:
        logger.warning("Unable to check for audio players, using mock player")
        return MockMP3Player(audio_config)