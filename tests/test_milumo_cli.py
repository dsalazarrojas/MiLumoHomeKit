"""Unit tests for milumo CLI Echo-name discrepancy helpers."""

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MILUMO_PATH = ROOT / "milumo"


def _load_milumo():
    # `milumo` has no .py suffix; build a loader explicitly.
    from importlib.machinery import SourceFileLoader

    loader = SourceFileLoader("milumo_cli", str(MILUMO_PATH))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["milumo_cli"] = mod
    loader.exec_module(mod)
    return mod


milumo = _load_milumo()


class TestClassifySayDevice(unittest.TestCase):
    ECHO = [
        "Echo Pop de mesa",
        "Echo Pop de baño",
        "En todas partes",
        "Echo pop de Daniel",
        "Echo Pop de angel",
    ]

    def test_exact_ok(self):
        status, suggestion = milumo._classify_say_device("Echo pop de Daniel", self.ECHO)
        self.assertEqual(status, "ok")
        self.assertIsNone(suggestion)

    def test_case_mismatch(self):
        status, suggestion = milumo._classify_say_device("Echo Pop de Daniel", self.ECHO)
        self.assertEqual(status, "case")
        self.assertEqual(suggestion, "Echo pop de Daniel")

    def test_everyone_alias(self):
        status, suggestion = milumo._classify_say_device("everyone", self.ECHO)
        self.assertEqual(status, "alias")
        self.assertEqual(suggestion, "En todas partes")

    def test_unknown_with_fuzzy(self):
        status, suggestion = milumo._classify_say_device("Echo Dot de Daniel", self.ECHO)
        self.assertEqual(status, "missing")
        self.assertEqual(suggestion, "Echo pop de Daniel")

    def test_unknown_no_match(self):
        status, suggestion = milumo._classify_say_device("Kitchen TV", self.ECHO)
        self.assertEqual(status, "missing")
        # may or may not have a weak fuzzy suggestion
        self.assertTrue(suggestion is None or suggestion in self.ECHO)


class TestCollectAndApply(unittest.TestCase):
    def test_collect_refs(self):
        data = {
            "alexa_devices": [
                {
                    "name": "Llego Paquete",
                    "type": "switch",
                    "commands": {
                        "on": {
                            "type": "alexa_say",
                            "message": "llego paquete",
                            "device": "Echo Pop de Daniel",
                        }
                    },
                },
                {
                    "name": "Avisa Cena",
                    "type": "switch",
                    "commands": {
                        "on": {
                            "type": "alexa_say",
                            "message": "avisa cena",
                            "device": "everyone",
                        }
                    },
                },
            ]
        }
        refs = milumo._collect_say_device_refs(data)
        self.assertEqual(len(refs), 2)
        names = {r["configured"] for r in refs}
        self.assertEqual(names, {"Echo Pop de Daniel", "everyone"})

    def test_apply_fix(self):
        data = {
            "alexa_devices": [
                {
                    "name": "Llego Paquete",
                    "type": "switch",
                    "commands": {
                        "on": {
                            "type": "alexa_say",
                            "message": "llego",
                            "device": "Echo Pop de Daniel",
                        }
                    },
                }
            ]
        }
        refs = milumo._collect_say_device_refs(data)
        milumo._apply_say_device_fix(data, refs[0], "Echo pop de Daniel")
        self.assertEqual(
            data["alexa_devices"][0]["commands"]["on"]["device"],
            "Echo pop de Daniel",
        )


class TestValidateStructural(unittest.TestCase):
    def test_validate_skip_echo_ok(self):
        # Smoke: milumo validate --skip-echo on real devices.json if present
        devices = ROOT / "config" / "devices.json"
        if not devices.exists():
            self.skipTest("no devices.json")
        import subprocess

        r = subprocess.run(
            [sys.executable, str(MILUMO_PATH), "validate", "--skip-echo"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


class TestValidateAutomations(unittest.TestCase):
    ECHO = [
        "Echo Pop de mesa",
        "Echo Pop de baño",
        "En todas partes",
        "Echo pop de Daniel",
        "Echo Pop de angel",
    ]

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())

    def tearDown(self):
        import shutil

        shutil.rmtree(self.dir, ignore_errors=True)

    def _write(self, config):
        path = self.dir / "automations.json"
        path.write_text(json.dumps(config, ensure_ascii=False))
        return path

    def test_valid_doorbell_rule(self):
        path = self._write({
            "poll_interval_seconds": 3,
            "automations": [{
                "name": "doorbell_vibration",
                "device_id": "abc123",
                "datapoint": "shock_state",
                "value": "vibration",
                "cooldown_seconds": 15,
                "ntfy": {"topic": "casa", "message": "Tocaron el interfon"},
                "alexa": {"text": "Tocaron el interfon", "device": "En todas partes"},
            }],
        })
        errors, warnings = milumo._validate_automations_file(path)
        self.assertEqual(errors, [])
        self.assertEqual(warnings, [])

    def test_missing_required_fields(self):
        path = self._write({"automations": [{"name": "x"}]})
        errors, _ = milumo._validate_automations_file(path)
        self.assertIn("automations[0].device_id is required for enabled rules", errors)
        self.assertIn("automations[0].datapoint is required for enabled rules", errors)
        self.assertIn("automations[0].value is required for enabled rules", errors)

    def test_disabled_rule_skipped(self):
        path = self._write({"automations": [{"enabled": False}]})
        errors, warnings = milumo._validate_automations_file(path)
        self.assertEqual(errors, [])
        self.assertEqual(warnings, [])

    def test_ntfy_and_alexa_require_text(self):
        path = self._write({
            "automations": [{
                "name": "x", "device_id": "d", "datapoint": "p", "value": "v",
                "ntfy": {}, "alexa": {},
            }],
        })
        errors, _ = milumo._validate_automations_file(path)
        self.assertIn("automations[0].ntfy.message is required", errors)
        self.assertIn("automations[0].alexa.text is required", errors)

    def test_ntfy_topic_blank_warns(self):
        path = self._write({
            "automations": [{
                "name": "x", "device_id": "d", "datapoint": "p", "value": "v",
                "ntfy": {"message": "m", "topic": "  "},
            }],
        })
        _, warnings = milumo._validate_automations_file(path)
        self.assertTrue(any("ntfy.topic" in w for w in warnings))

    def test_echo_device_check(self):
        path = self._write({
            "automations": [{
                "name": "x", "device_id": "d", "datapoint": "p", "value": "v",
                "alexa": {"text": "t", "device": "Kitchen TV"},
            }],
        })
        _, warnings = milumo._validate_automations_file(path, echo_devices=self.ECHO)
        self.assertTrue(any("Kitchen TV" in w and "does not match" in w for w in warnings))

        # Broadcast group is a valid target
        path2 = self._write({
            "automations": [{
                "name": "x", "device_id": "d", "datapoint": "p", "value": "v",
                "alexa": {"text": "t", "device": "En todas partes"},
            }],
        })
        _, warnings2 = milumo._validate_automations_file(path2, echo_devices=self.ECHO)
        self.assertEqual(warnings2, [])

        # "everyone" alias flagged with a concrete suggestion
        path3 = self._write({
            "automations": [{
                "name": "x", "device_id": "d", "datapoint": "p", "value": "v",
                "alexa": {"text": "t", "device": "everyone"},
            }],
        })
        _, warnings3 = milumo._validate_automations_file(path3, echo_devices=self.ECHO)
        self.assertTrue(any("En todas partes" in w for w in warnings3))

    def test_invalid_json(self):
        path = self.dir / "automations.json"
        path.write_text("{not json")
        errors, _ = milumo._validate_automations_file(path)
        self.assertTrue(any("invalid JSON" in e for e in errors))


if __name__ == "__main__":
    unittest.main()
