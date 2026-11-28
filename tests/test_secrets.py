"""Tests for core/secrets.py and the .env-first config manager.

The contract these lock down:
  * precedence is environment -> .env -> legacy JSON, and nothing else;
  * a secret is never returned unredacted by `audit()` / `redact()`;
  * `load_api_keys()` moves a legacy secret to .env once and then stops
    reporting it from the JSON;
  * saving the Gemini key writes .env and removes the legacy field.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import secrets


class SecretResolutionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        patcher = patch.object(secrets, "_PROJECT_ROOT", self.root)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.temp.cleanup)
        patcher2 = patch.object(secrets, "_ENV_PATH", self.root / ".env")
        patcher2.start()
        self.addCleanup(patcher2.stop)
        # Start every test from a known-clean environment.
        for name in secrets.SECRET_FIELDS.values():
            os.environ.pop(name, None)

    def _write_config(self, data: dict) -> None:
        (self.root / "config").mkdir(exist_ok=True)
        (self.root / "config" / "api_keys.json").write_text(json.dumps(data), encoding="utf-8")

    def test_environment_wins_over_everything(self):
        self._write_config({"gemini_api_key": "from-config"})
        with patch.dict(os.environ, {"GEMINI_API_KEY": "from-env"}, clear=False):
            self.assertEqual(secrets.get("gemini_api_key"), "from-env")

    def test_legacy_json_is_the_last_resort(self):
        self._write_config({"gemini_api_key": "from-config"})
        self.assertEqual(secrets.get("gemini_api_key"), "from-config")

    def test_unset_secret_returns_default(self):
        self.assertEqual(secrets.get("gemini_api_key", default=""), "")
        self.assertEqual(secrets.get("gemini_api_key", default="x"), "x")

    def test_blank_values_count_as_unset(self):
        self._write_config({"gemini_api_key": "   "})
        with patch.dict(os.environ, {"GEMINI_API_KEY": "   "}, clear=False):
            self.assertEqual(secrets.get("gemini_api_key"), "")

    def test_opensky_credentials_fall_back_to_flight_tracker_file(self):
        (self.root / "flight_tracker").mkdir()
        (self.root / "flight_tracker" / "credentials.json").write_text(
            json.dumps({"clientId": "cid", "clientSecret": "csecret"}), encoding="utf-8")
        self.assertEqual(secrets.get("opensky_client_id"), "cid")
        self.assertEqual(secrets.get("opensky_client_secret"), "csecret")

    def test_redact_never_returns_the_value(self):
        value = "AQ.Ab8RN6IByVyvCSfSGrTSt_72ydSbF"
        shown = secrets.redact(value)
        self.assertNotIn(value, shown)
        self.assertLess(len(shown), len(value) + 6)
        self.assertEqual(secrets.redact(""), "(not set)")

    def test_audit_reports_status_without_values(self):
        self._write_config({"gemini_api_key": "secret-value-here"})
        report = secrets.audit()
        self.assertTrue(report["gemini_api_key"]["set"])
        self.assertEqual(report["gemini_api_key"]["source"], "config")
        self.assertNotIn("secret-value-here", json.dumps(report))

    def test_mask_config_secrets_blanks_values(self):
        masked = secrets.mask_config_secrets(
            {"gemini_api_key": "abc", "assistant_name": "JARVIS"})
        self.assertEqual(masked["gemini_api_key"], "(in .env)")
        self.assertEqual(masked["assistant_name"], "JARVIS")


class ConfigManagerMigrationTests(unittest.TestCase):
    """load_api_keys()/save_api_keys() against a throwaway config dir."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        config_dir = self.root / "config"
        config_dir.mkdir()
        self.config_file = config_dir / "api_keys.json"
        self.env_file = self.root / ".env"

        from memory import config_manager as cm
        self.cm = cm
        patcher = patch.object(cm, "CONFIG_DIR", config_dir)
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = patch.object(cm, "CONFIG_FILE", self.config_file)
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = patch.object(cm, "ENV_FILE", self.env_file)
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = patch.object(cm, "_MIGRATION_DONE", False)
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = patch.object(secrets, "_PROJECT_ROOT", self.root)
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = patch.object(secrets, "_ENV_PATH", self.env_file)
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in secrets.SECRET_FIELDS.values():
            os.environ.pop(name, None)

    def tearDown(self):
        self.temp.cleanup()

    def test_first_load_moves_legacy_secret_to_env_and_removes_it(self):
        self.config_file.write_text(
            json.dumps({"gemini_api_key": "legacy-key", "assistant_name": "JARVIS"}),
            encoding="utf-8")

        self.cm.load_api_keys()

        self.assertIn("GEMINI_API_KEY=legacy-key", self.env_file.read_text(encoding="utf-8"))
        on_disk = json.loads(self.config_file.read_text(encoding="utf-8"))
        self.assertNotIn("gemini_api_key", on_disk)
        self.assertEqual(on_disk["assistant_name"], "JARVIS")

    def test_save_api_keys_writes_env_not_config(self):
        self.config_file.write_text(json.dumps({}), encoding="utf-8")
        self.env_file.write_text("# my notes\nOTHER=1\n", encoding="utf-8")

        self.cm.save_api_keys("new-key")

        env_text = self.env_file.read_text(encoding="utf-8")
        self.assertIn("GEMINI_API_KEY=new-key", env_text)
        self.assertIn("# my notes", env_text)          # untouched lines survive
        self.assertNotIn("gemini_api_key", json.loads(self.config_file.read_text(encoding="utf-8")))

    def test_env_values_with_spaces_are_quoted(self):
        self.config_file.write_text(json.dumps({}), encoding="utf-8")
        self.cm._write_env_values({"TELEGRAM_BOT_TOKEN": "has space"})
        self.assertIn('TELEGRAM_BOT_TOKEN="has space"', self.env_file.read_text(encoding="utf-8"))

    def test_migration_twice_is_a_no_op(self):
        self.config_file.write_text(json.dumps({"gemini_api_key": "legacy"}), encoding="utf-8")
        self.cm.load_api_keys()
        first = self.env_file.read_text(encoding="utf-8")
        self.cm._MIGRATION_DONE = False          # simulate a second process
        self.cm.load_api_keys()
        self.assertEqual(first, self.env_file.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
