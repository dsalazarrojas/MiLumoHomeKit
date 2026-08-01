"""OAuth token storage concurrency and validate_access_token behavior."""

from __future__ import annotations

import concurrent.futures
import json
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from oauth_server import OAuthServer, OAuthStorage


class OAuthStorageTests(unittest.TestCase):
    def test_concurrent_saves_do_not_raise(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "oauth_tokens.json"
            storage = OAuthStorage(path)

            def writer(i: int) -> None:
                storage.save(
                    {
                        "auth_codes": {},
                        "access_tokens": {f"tok-{i}": {"username": "u", "expires_at": "2099-01-01T00:00:00+00:00"}},
                        "refresh_tokens": {},
                    }
                )

            with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
                list(pool.map(writer, range(40)))

            data = storage.load()
            self.assertIn("access_tokens", data)
            self.assertTrue(path.is_file())
            # Final file is valid JSON (no torn write).
            json.loads(path.read_text(encoding="utf-8"))

    def test_validate_does_not_rewrite_file_for_valid_token(self):
        with TemporaryDirectory() as tmp:
            config_dir = Path(tmp)
            token_path = config_dir / "oauth_tokens.json"
            token_path.write_text(
                json.dumps(
                    {
                        "auth_codes": {},
                        "access_tokens": {
                            "good-token": {
                                "username": "owner",
                                "expires_at": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(),
                            }
                        },
                        "refresh_tokens": {},
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            mtime_before = token_path.stat().st_mtime_ns

            with patch.dict(
                "os.environ",
                {
                    "MILUMO_OAUTH_ISSUER": "https://example.test",
                    "MILUMO_OAUTH_CLIENT_ID": "client",
                    "MILUMO_OAUTH_CLIENT_SECRET": "secret",
                    "MILUMO_OAUTH_USERNAME": "owner",
                    "MILUMO_OAUTH_PASSWORD_HASH": "unused",
                    "MILUMO_OAUTH_SESSION_SECRET": "session",
                    "MILUMO_OAUTH_REDIRECT_ALLOWLIST": "https://layla.amazon.com/api/skill/link",
                },
                clear=False,
            ):
                server = OAuthServer(config_dir)
                self.assertTrue(server.validate_access_token("good-token"))
                self.assertTrue(server.validate_access_token("good-token"))

            mtime_after = token_path.stat().st_mtime_ns
            self.assertEqual(mtime_before, mtime_after)

    def test_concurrent_validate_does_not_crash(self):
        with TemporaryDirectory() as tmp:
            config_dir = Path(tmp)
            token_path = config_dir / "oauth_tokens.json"
            token_path.write_text(
                json.dumps(
                    {
                        "auth_codes": {},
                        "access_tokens": {
                            "good-token": {
                                "username": "owner",
                                "expires_at": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(),
                            }
                        },
                        "refresh_tokens": {},
                    }
                )
                + "\n",
                encoding="utf-8",
            )

            with patch.dict(
                "os.environ",
                {
                    "MILUMO_OAUTH_ISSUER": "https://example.test",
                    "MILUMO_OAUTH_CLIENT_ID": "client",
                    "MILUMO_OAUTH_CLIENT_SECRET": "secret",
                    "MILUMO_OAUTH_USERNAME": "owner",
                    "MILUMO_OAUTH_PASSWORD_HASH": "unused",
                    "MILUMO_OAUTH_SESSION_SECRET": "session",
                    "MILUMO_OAUTH_REDIRECT_ALLOWLIST": "https://layla.amazon.com/api/skill/link",
                },
                clear=False,
            ):
                server = OAuthServer(config_dir)

                def check(_: int) -> bool:
                    return server.validate_access_token("good-token")

                with concurrent.futures.ThreadPoolExecutor(max_workers=20) as pool:
                    results = list(pool.map(check, range(60)))

            self.assertTrue(all(results))


if __name__ == "__main__":
    unittest.main()
