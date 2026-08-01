"""Tests for Tampermonkey userscript publishing routes."""

import os
import unittest
import zipfile
import io
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from rest_api_server import RestAPIServer


SAMPLE = """// ==UserScript==
// @name         Demo
// @namespace    http://tampermonkey.net/
// @version      1.0
// @match        https://example.com/*
// @downloadURL  https://old.example/x.user.js
// @updateURL    https://old.example/x.user.js
// ==/UserScript==
console.log(1);
"""


class TmScriptsRoutesTests(unittest.TestCase):
    def setUp(self):
        self._tmpdir = TemporaryDirectory()
        self.scripts_dir = Path(self._tmpdir.name)
        (self.scripts_dir / "Demo.user.js").write_text(SAMPLE, encoding="utf-8")
        self.env = {
            "TM_SCRIPTS_TOKEN": "tokensecret123",
            "TM_SCRIPTS_DIR": str(self.scripts_dir),
            "TM_PUBLIC_BASE_URL": "https://alexaapi.gic.mx",
            "MILUMO_MANAGEMENT_TOKEN": "mgmt",
        }
        self._patcher = patch.dict(os.environ, self.env, clear=False)
        self._patcher.start()
        self.server = RestAPIServer(port=0, host="127.0.0.1")
        self.client = self.server.app.test_client()

    def tearDown(self):
        self._patcher.stop()
        self._tmpdir.cleanup()

    def test_wrong_token_is_404(self):
        r = self.client.get("/tm/wrong/scripts/Demo.user.js")
        self.assertEqual(r.status_code, 404)

    def test_serve_rewrites_update_urls(self):
        r = self.client.get("/tm/tokensecret123/scripts/Demo.user.js")
        self.assertEqual(r.status_code, 200)
        body = r.get_data(as_text=True)
        expected = "https://alexaapi.gic.mx/tm/tokensecret123/scripts/Demo.user.js"
        self.assertIn(expected, body)
        self.assertIn("// @downloadURL", body)
        self.assertIn("// @updateURL", body)
        self.assertNotIn("old.example", body)

    def test_index_lists_scripts(self):
        r = self.client.get("/tm/tokensecret123/")
        self.assertEqual(r.status_code, 200)
        data = r.get_json()
        self.assertTrue(data["success"])
        self.assertEqual(data["count"], 1)
        self.assertIn("export.zip", data["export_zip"])

    def test_export_zip_importable(self):
        r = self.client.get("/tm/tokensecret123/export.zip")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.mimetype, "application/zip")
        with zipfile.ZipFile(io.BytesIO(r.data)) as zf:
            names = zf.namelist()
            self.assertEqual(names, ["Demo.user.js"])
            content = zf.read("Demo.user.js").decode("utf-8")
            self.assertIn("alexaapi.gic.mx/tm/tokensecret123/scripts/Demo.user.js", content)

    def test_path_traversal_rejected(self):
        r = self.client.get("/tm/tokensecret123/scripts/../Demo.user.js")
        # Flask may normalize; either 400 or 404 is fine, never 200 with escape
        self.assertNotEqual(r.status_code, 200)

    def test_management_routes_still_protected(self):
        self.assertEqual(self.client.get("/status").status_code, 401)
        self.assertEqual(self.client.get("/health").status_code, 200)


if __name__ == "__main__":
    unittest.main()
