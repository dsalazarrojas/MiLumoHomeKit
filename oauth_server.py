"""
Minimal OAuth 2.0 authorization server for Alexa account linking.

This implementation is intended for a single-owner self-hosted deployment.
It supports:
- Authorization Code grant with PKCE (S256)
- Refresh token grant
- Bearer token validation for Alexa Smart Home directives
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import secrets
import tempfile
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple, TypeVar
from urllib.parse import urlparse
from urllib.parse import urlencode

T = TypeVar("T")

from flask import Request, Response, redirect, render_template_string, request, session
from werkzeug.security import check_password_hash

logger = logging.getLogger(__name__)

UTC = timezone.utc
DEFAULT_AMAZON_REDIRECT_HOSTS = (
    "layla.amazon.com",
    "pitangui.amazon.com",
    "alexa.amazon.com",
    "alexa.amazon.ca",
    "alexa.amazon.com.au",
    "alexa.amazon.co.uk",
    "alexa.amazon.de",
    "alexa.amazon.es",
    "alexa.amazon.fr",
    "alexa.amazon.in",
    "alexa.amazon.it",
    "alexa.amazon.co.jp",
    "alexa.amazon.com.mx",
)


LOGIN_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>MiLumo OAuth Login</title>
  <style>
    :root {
      --bg: #f4efe5;
      --panel: #fffaf2;
      --border: #d9c8ab;
      --text: #2f2418;
      --muted: #6d5a45;
      --accent: #9c4f21;
      --accent-dark: #7e3f18;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      min-height: 100vh;
      font-family: Georgia, "Iowan Old Style", serif;
      background:
        radial-gradient(circle at top left, rgba(156,79,33,0.18), transparent 28%),
        linear-gradient(135deg, #f5f0e8 0%, #efe2ce 100%);
      color: var(--text);
      display: grid;
      place-items: center;
      padding: 24px;
    }
    .panel {
      width: min(100%, 420px);
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 20px;
      padding: 28px;
      box-shadow: 0 18px 50px rgba(82, 52, 24, 0.12);
    }
    h1 {
      margin: 0 0 10px;
      font-size: 1.9rem;
    }
    p {
      margin: 0 0 18px;
      color: var(--muted);
      line-height: 1.45;
    }
    label {
      display: block;
      margin: 14px 0 6px;
      font-size: 0.95rem;
      font-weight: 600;
    }
    input {
      width: 100%;
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 12px 14px;
      font: inherit;
      background: #fff;
      color: var(--text);
    }
    button {
      margin-top: 18px;
      width: 100%;
      border: 0;
      border-radius: 12px;
      padding: 12px 14px;
      font: inherit;
      font-weight: 700;
      color: #fff;
      background: var(--accent);
      cursor: pointer;
    }
    button:hover { background: var(--accent-dark); }
    .error {
      margin-bottom: 12px;
      padding: 12px 14px;
      border-radius: 12px;
      background: #fff1ea;
      border: 1px solid #e0b29a;
      color: #8f3f14;
    }
  </style>
</head>
<body>
  <form class="panel" method="post" action="/oauth/login">
    <h1>Link MiLumoHomeKit</h1>
    <p>Sign in to authorize Alexa to access your home bridge.</p>
    {% if error %}
    <div class="error">{{ error }}</div>
    {% endif %}
    <input type="hidden" name="next" value="{{ next_url }}">
    <label for="username">Username</label>
    <input id="username" name="username" autocomplete="username" required>
    <label for="password">Password</label>
    <input id="password" name="password" type="password" autocomplete="current-password" required>
    <button type="submit">Continue</button>
  </form>
</body>
</html>
"""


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


@dataclass
class OAuthConfig:
    enabled: bool
    issuer: str
    client_id: str
    client_secret: str
    username: str
    password_hash: str
    session_secret: str
    redirect_allowlist: Tuple[str, ...]
    token_ttl_seconds: int = 3600
    refresh_ttl_seconds: int = 60 * 60 * 24 * 180
    code_ttl_seconds: int = 600


class OAuthStorage:
    """File-backed token storage so account linking survives process restarts.

    Concurrent Alexa ReportState storms previously raced on a shared
    ``oauth_tokens.tmp`` path: one thread renamed the temp file away while
    another still held it, raising FileNotFoundError and returning HTTP 500
    (Alexa then says the device must be "connected" first).  Saves now use a
    unique temp name + process-wide lock, and validators only rewrite the file
    when purge actually removed entries.
    """

    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def load(self) -> Dict[str, Any]:
        with self._lock:
            return self._load_unlocked()

    def save(self, data: Dict[str, Any]) -> None:
        with self._lock:
            self._save_unlocked(data)

    def mutate(self, mutator: Callable[[Dict[str, Any]], Tuple[bool, T]]) -> T:
        """Load, mutate, and optionally save under one lock.

        ``mutator(data)`` returns ``(should_save, result)``.
        """
        with self._lock:
            data = self._load_unlocked()
            should_save, result = mutator(data)
            if should_save:
                self._save_unlocked(data)
            return result

    def _load_unlocked(self) -> Dict[str, Any]:
        if not self.path.is_file():
            return {"auth_codes": {}, "access_tokens": {}, "refresh_tokens": {}}
        with self.path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
        for key in ("auth_codes", "access_tokens", "refresh_tokens"):
            data.setdefault(key, {})
        return data

    def _save_unlocked(self, data: Dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(
            prefix=f".{self.path.name}.",
            suffix=".tmp",
            dir=str(self.path.parent),
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(data, handle, indent=2, ensure_ascii=False)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, self.path)
        except Exception:
            try:
                os.unlink(temp_name)
            except OSError:
                pass
            raise


class OAuthServer:
    """Minimal OAuth server for Alexa account linking."""

    def __init__(self, config_dir: Path):
        self.config_dir = config_dir
        self.config_dir.mkdir(parents=True, exist_ok=True)
        self.storage = OAuthStorage(config_dir / "oauth_tokens.json")
        self.config = self._load_config()

    @classmethod
    def from_environment(cls, config_dir: str | Path = "config") -> "OAuthServer":
        return cls(Path(config_dir))

    def _load_config(self) -> OAuthConfig:
        issuer = (os.environ.get("MILUMO_OAUTH_ISSUER") or "").strip()
        client_id = (os.environ.get("MILUMO_OAUTH_CLIENT_ID") or "").strip()
        client_secret = (os.environ.get("MILUMO_OAUTH_CLIENT_SECRET") or "").strip()
        username = (os.environ.get("MILUMO_OAUTH_USERNAME") or "").strip()
        password_hash = (os.environ.get("MILUMO_OAUTH_PASSWORD_HASH") or "").strip()
        session_secret = (os.environ.get("MILUMO_OAUTH_SESSION_SECRET") or "").strip()
        raw_allowlist = (os.environ.get("MILUMO_OAUTH_REDIRECT_ALLOWLIST") or "").strip()
        allowlist = tuple(item.strip() for item in raw_allowlist.split(",") if item.strip())

        enabled = all([issuer, client_id, client_secret, username, password_hash, session_secret])
        return OAuthConfig(
            enabled=enabled,
            issuer=issuer,
            client_id=client_id,
            client_secret=client_secret,
            username=username,
            password_hash=password_hash,
            session_secret=session_secret,
            redirect_allowlist=allowlist,
        )

    def is_enabled(self) -> bool:
        return self.config.enabled

    def get_session_secret(self) -> Optional[str]:
        return self.config.session_secret if self.config.enabled else None

    def health_payload(self) -> Dict[str, Any]:
        return {
            "enabled": self.config.enabled,
            "issuer": self.config.issuer or None,
            "client_id_configured": bool(self.config.client_id),
            "client_secret_configured": bool(self.config.client_secret),
            "username_configured": bool(self.config.username),
            "password_hash_configured": bool(self.config.password_hash),
            "session_secret_configured": bool(self.config.session_secret),
            "redirect_allowlist": list(self.config.redirect_allowlist),
        }

    def render_login(self, next_url: str, error: Optional[str] = None) -> str:
        return render_template_string(LOGIN_TEMPLATE, next_url=next_url, error=error)

    def authenticate_login(self, username: str, password: str) -> bool:
        if not self.config.enabled:
            return False
        if username != self.config.username:
            return False
        return check_password_hash(self.config.password_hash, password)

    def start_login_session(self, username: str) -> None:
        session["oauth_user"] = username
        session["oauth_login_time"] = isoformat(utc_now())

    def clear_login_session(self) -> None:
        session.pop("oauth_user", None)
        session.pop("oauth_login_time", None)

    def is_logged_in(self) -> bool:
        return session.get("oauth_user") == self.config.username

    def authorize(self, req: Request) -> Response:
        validation_error = self._validate_authorize_request(req)
        if validation_error:
            return validation_error

        if not self.is_logged_in():
            next_url = req.full_path if req.query_string else req.path
            return redirect(f"/oauth/login?{urlencode({'next': next_url})}")

        code = secrets.token_urlsafe(32)
        now = utc_now()
        data = self.storage.load()
        self._purge_expired(data, now=now)
        data["auth_codes"][code] = {
            "client_id": req.args["client_id"],
            "redirect_uri": req.args["redirect_uri"],
            "code_challenge": req.args["code_challenge"],
            "code_challenge_method": req.args.get("code_challenge_method", "S256"),
            "scope": req.args.get("scope", ""),
            "username": self.config.username,
            "created_at": isoformat(now),
            "expires_at": isoformat(now + timedelta(seconds=self.config.code_ttl_seconds)),
        }
        self.storage.save(data)

        params = {"code": code}
        if req.args.get("state"):
            params["state"] = req.args["state"]
        return redirect(f"{req.args['redirect_uri']}?{urlencode(params)}")

    def token(self, form: Dict[str, str]) -> Tuple[Dict[str, Any], int]:
        if not self.config.enabled:
            return self._oauth_error("server_error", "OAuth is not enabled."), 503

        client_id = (form.get("client_id") or "").strip()
        client_secret = (form.get("client_secret") or "").strip()
        if client_id != self.config.client_id or client_secret != self.config.client_secret:
            return self._oauth_error("invalid_client", "Client authentication failed."), 401

        grant_type = (form.get("grant_type") or "").strip()
        if grant_type == "authorization_code":
            return self._exchange_authorization_code(form)
        if grant_type == "refresh_token":
            return self._exchange_refresh_token(form)
        return self._oauth_error("unsupported_grant_type", "Unsupported grant type."), 400

    def validate_access_token(self, token: Optional[str]) -> bool:
        if not self.config.enabled:
            return True
        if not token:
            return False

        def _check(data: Dict[str, Any]) -> Tuple[bool, bool]:
            # Only rewrite the token file when purge actually removed entries.
            # Valid tokens used to force a save on every ReportState, racing
            # concurrent writes and crashing the directive handler with 500.
            purged = self._purge_expired(data)
            token_data = data["access_tokens"].get(token)
            if not token_data:
                return purged > 0, False
            valid = token_data.get("username") == self.config.username
            return purged > 0, valid

        return self.storage.mutate(_check)

    def _exchange_authorization_code(self, form: Dict[str, str]) -> Tuple[Dict[str, Any], int]:
        code = (form.get("code") or "").strip()
        redirect_uri = (form.get("redirect_uri") or "").strip()
        code_verifier = (form.get("code_verifier") or "").strip()

        if not code or not redirect_uri or not code_verifier:
            return self._oauth_error("invalid_request", "Missing code, redirect_uri, or code_verifier."), 400

        data = self.storage.load()
        self._purge_expired(data)
        code_data = data["auth_codes"].pop(code, None)
        if not code_data:
            self.storage.save(data)
            return self._oauth_error("invalid_grant", "Authorization code is invalid or expired."), 400

        if redirect_uri != code_data.get("redirect_uri"):
            self.storage.save(data)
            return self._oauth_error("invalid_grant", "redirect_uri mismatch."), 400

        if code_data.get("client_id") != self.config.client_id:
            self.storage.save(data)
            return self._oauth_error("invalid_grant", "client_id mismatch."), 400

        if not self._verify_pkce(
            code_verifier=code_verifier,
            expected_challenge=code_data.get("code_challenge", ""),
            method=code_data.get("code_challenge_method", "S256"),
        ):
            self.storage.save(data)
            return self._oauth_error("invalid_grant", "PKCE verification failed."), 400

        token_response = self._issue_tokens(data, username=code_data["username"], scope=code_data.get("scope", ""))
        self.storage.save(data)
        return token_response, 200

    def _exchange_refresh_token(self, form: Dict[str, str]) -> Tuple[Dict[str, Any], int]:
        refresh_token = (form.get("refresh_token") or "").strip()
        if not refresh_token:
            return self._oauth_error("invalid_request", "Missing refresh_token."), 400

        data = self.storage.load()
        self._purge_expired(data)
        refresh_data = data["refresh_tokens"].get(refresh_token)
        if not refresh_data:
            self.storage.save(data)
            return self._oauth_error("invalid_grant", "Refresh token is invalid or expired."), 400

        token_response = self._issue_tokens(
            data,
            username=refresh_data["username"],
            scope=refresh_data.get("scope", ""),
            rotate_from=refresh_token,
        )
        self.storage.save(data)
        return token_response, 200

    def _issue_tokens(
        self,
        data: Dict[str, Any],
        username: str,
        scope: str,
        rotate_from: Optional[str] = None,
    ) -> Dict[str, Any]:
        now = utc_now()
        access_token = secrets.token_urlsafe(48)
        refresh_token = secrets.token_urlsafe(48)
        access_expires_at = now + timedelta(seconds=self.config.token_ttl_seconds)
        refresh_expires_at = now + timedelta(seconds=self.config.refresh_ttl_seconds)

        if rotate_from:
            data["refresh_tokens"].pop(rotate_from, None)

        data["access_tokens"][access_token] = {
            "username": username,
            "scope": scope,
            "created_at": isoformat(now),
            "expires_at": isoformat(access_expires_at),
        }
        data["refresh_tokens"][refresh_token] = {
            "username": username,
            "scope": scope,
            "created_at": isoformat(now),
            "expires_at": isoformat(refresh_expires_at),
        }

        return {
            "access_token": access_token,
            "refresh_token": refresh_token,
            "token_type": "bearer",
            "expires_in": self.config.token_ttl_seconds,
            "scope": scope,
        }

    def _validate_authorize_request(self, req: Request) -> Optional[Response]:
        if not self.config.enabled:
            return self._json_response(self._oauth_error("server_error", "OAuth is not enabled."), 503)

        response_type = (req.args.get("response_type") or "").strip()
        client_id = (req.args.get("client_id") or "").strip()
        redirect_uri = (req.args.get("redirect_uri") or "").strip()
        code_challenge = (req.args.get("code_challenge") or "").strip()
        code_challenge_method = (req.args.get("code_challenge_method") or "").strip()

        if response_type != "code":
            return self._json_response(self._oauth_error("unsupported_response_type", "response_type must be code."), 400)
        if client_id != self.config.client_id:
            return self._json_response(self._oauth_error("unauthorized_client", "Unknown client_id."), 400)
        if not redirect_uri:
            return self._json_response(self._oauth_error("invalid_request", "redirect_uri is required."), 400)
        if not self._is_allowed_redirect_uri(redirect_uri):
            return self._json_response(self._oauth_error("invalid_request", "redirect_uri is not allowed."), 400)
        if not code_challenge:
            return self._json_response(self._oauth_error("invalid_request", "code_challenge is required."), 400)
        if code_challenge_method != "S256":
            return self._json_response(self._oauth_error("invalid_request", "code_challenge_method must be S256."), 400)
        return None

    def _is_allowed_redirect_uri(self, redirect_uri: str) -> bool:
        parsed = urlparse(redirect_uri)
        if parsed.scheme != "https":
            return False

        if self.config.redirect_allowlist:
            return redirect_uri in self.config.redirect_allowlist

        return (
            parsed.netloc in DEFAULT_AMAZON_REDIRECT_HOSTS
            and parsed.path.startswith("/api/skill/link/")
        )

    def _verify_pkce(self, code_verifier: str, expected_challenge: str, method: str) -> bool:
        if method != "S256":
            return False
        digest = hashlib.sha256(code_verifier.encode("utf-8")).digest()
        computed = base64.urlsafe_b64encode(digest).decode("utf-8").rstrip("=")
        return secrets.compare_digest(computed, expected_challenge)

    def _purge_expired(self, data: Dict[str, Any], now: Optional[datetime] = None) -> int:
        """Remove expired tokens. Returns how many entries were deleted."""
        current = now or utc_now()
        removed = 0
        for bucket_name in ("auth_codes", "access_tokens", "refresh_tokens"):
            bucket = data.get(bucket_name, {})
            expired_keys = []
            for key, value in bucket.items():
                expires_at = parse_timestamp(value.get("expires_at"))
                if expires_at and expires_at <= current:
                    expired_keys.append(key)
            for key in expired_keys:
                bucket.pop(key, None)
                removed += 1
        return removed

    def _oauth_error(self, error: str, description: str) -> Dict[str, str]:
        return {
            "error": error,
            "error_description": description,
        }

    def _json_response(self, payload: Dict[str, Any], status_code: int) -> Response:
        from flask import jsonify

        return jsonify(payload), status_code


def extract_access_token_from_directive(directive: Dict[str, Any]) -> Optional[str]:
    """Read the OAuth bearer token from Alexa directives."""
    root = directive.get("directive", {})
    payload_scope = root.get("payload", {}).get("scope", {})
    endpoint_scope = root.get("endpoint", {}).get("scope", {})

    for scope in (payload_scope, endpoint_scope):
        if isinstance(scope, dict) and scope.get("type") == "BearerToken" and scope.get("token"):
            return str(scope["token"])
    return None
