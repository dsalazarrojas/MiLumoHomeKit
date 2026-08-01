"""Optional Tuya Message Service (Pulsar) consumer.

Tuya's Message Service delivers encrypted ``dp_report`` messages and retains
unacknowledged messages while a consumer is disconnected.  This module keeps
the dependency optional so MiLumo can still start when Pulsar support has not
yet been installed or configured.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import threading
from typing import Any, Callable, Dict, Optional

logger = logging.getLogger(__name__)


def _pulsar_authentication(access_id: str, access_secret: str) -> Any:
    """Create the authentication object required by Tuya's Pulsar service."""
    import pulsar

    secret_md5 = hashlib.md5(access_secret.encode("utf-8")).hexdigest()
    combined_md5 = hashlib.md5((access_id + secret_md5).encode("utf-8")).hexdigest()
    password = '"' + combined_md5[8:24] + '"}'
    username = '{{"username": "{}","password"'.format(access_id)
    return pulsar.AuthenticationBasic(username, password, "auth1")


def decrypt_message_payload(raw_payload: bytes, properties: Dict[str, Any], access_secret: str) -> Dict[str, Any]:
    """Decrypt and decode a Tuya Pulsar message using Tuya's wire format."""
    from Crypto.Cipher import AES

    envelope = json.loads(raw_payload.decode("utf-8"))
    encrypted = base64.b64decode(envelope["data"])
    key = access_secret[8:24].encode("utf-8")
    mode = properties.get("em") or envelope.get("encryptType")
    if mode == "aes_gcm":
        nonce = encrypted[:12]
        ciphertext = encrypted[12:-16]
        tag = encrypted[-16:]
        plain = AES.new(key, AES.MODE_GCM, nonce=nonce).decrypt_and_verify(ciphertext, tag)
    else:
        plain = AES.new(key, AES.MODE_ECB).decrypt(encrypted)
    return json.loads(plain.decode("utf-8").replace("\r", "").replace("\n", "").replace("\f", ""))


class TuyaPulsarConsumer:
    """Run a reconnecting Tuya Pulsar consumer in a daemon thread."""

    def __init__(
        self,
        *,
        access_id: str,
        access_secret: str,
        server_url: str,
        environment: str,
        on_message: Callable[[Dict[str, Any]], None],
        subscription_name: str = "milumo-tuya-events",
    ):
        self.access_id = access_id
        self.access_secret = access_secret
        self.server_url = server_url
        self.environment = environment
        self.on_message = on_message
        if subscription_name == "milumo-tuya-events":
            subscription_name = f"{access_id}-sub"
        self.subscription_name = subscription_name
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    @staticmethod
    def dependencies_available() -> bool:
        try:
            import pulsar  # noqa: F401
            from Crypto.Cipher import AES  # noqa: F401
            return True
        except ImportError:
            return False

    def start(self) -> bool:
        if not self.dependencies_available():
            logger.warning("Tuya Pulsar disabled: install pulsar-client and pycryptodome")
            return False
        if self._thread and self._thread.is_alive():
            return True
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="tuya-pulsar", daemon=True)
        self._thread.start()
        return True

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=timeout)
        self._thread = None

    def _run(self) -> None:
        import pulsar

        topic = f"{self.access_id}/out/{self.environment}"
        while not self._stop.is_set():
            client = consumer = None
            try:
                client = pulsar.Client(
                    self.server_url,
                    authentication=_pulsar_authentication(self.access_id, self.access_secret),
                    tls_allow_insecure_connection=True,
                )
                consumer = client.subscribe(
                    topic,
                    self.subscription_name,
                    consumer_type=pulsar.ConsumerType.Failover,
                )
                logger.info("Tuya Pulsar consumer connected (environment=%s)", self.environment)
                while not self._stop.is_set():
                    try:
                        message = consumer.receive(timeout_millis=1000)
                    except pulsar.Timeout:
                        continue
                    try:
                        payload = decrypt_message_payload(
                            message.data(), message.properties(), self.access_secret
                        )
                        self.on_message(payload)
                        consumer.acknowledge(message)
                    except Exception:
                        logger.exception("Failed to process Tuya Pulsar message; leaving it unacknowledged")
            except Exception:
                if not self._stop.is_set():
                    logger.exception("Tuya Pulsar consumer disconnected; retrying in 10 seconds")
                    self._stop.wait(10)
            finally:
                try:
                    if consumer is not None:
                        consumer.close()
                finally:
                    if client is not None:
                        client.close()
