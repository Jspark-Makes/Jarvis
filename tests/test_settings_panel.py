"""Tests for jarvis/ui/settings.py — the desktop settings backend.

Security properties these lock down:
  * a stored secret is NEVER returned to the page (`getSecrets` is status-only);
  * a blank `setSecret` is refused rather than wiping a working key;
  * writing a permission re-arms the live dispatcher table;
  * an irreversible tool cannot be lowered to auto;
  * an unknown command returns an envelope instead of raising.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import permissions as tool_permissions
from core import secrets
from jarvis.ui import settings


class SettingsBackendTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "config").mkdir()
        (self.root / "plugins").mkdir()
        self.config_file = self.root / "config" / "api_keys.json"
        self.config_file.write_text(json.dumps({}), encoding="utf-8")
        self.env_file = self.root / ".env"

        from memory import config_manager as cm
        self.cm = cm
        patches = [
            patch.object(cm, "CONFIG_DIR", self.root / "config"),
            patch.object(cm, "CONFIG_FILE", self.config_file),
            patch.object(cm, "ENV_FILE", self.env_file),
            patch.object(cm, "BASE_DIR", self.root),
            patch.object(secrets, "_PROJECT_ROOT", self.root),
            patch.object(secrets, "_ENV_PATH", self.env_file),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        for name in secrets.SECRET_FIELDS.values():
            os.environ.pop(name, None)
        tool_permissions.load_from_config({})

    def tearDown(self):
        self.temp.cleanup()

    # ── Envelope ────────────────────────────────────────────────────────────

    def test_unknown_command_returns_an_envelope_not_an_exception(self):
        result = settings.handle("doesNotExist")
        self.assertFalse(result["ok"])
        self.assertIn("Unknown settings command", result["error"])

    def test_set_ollama_persists_url_and_model(self):
        result = settings.handle("setOllama", {
            "base_url": "http://127.0.0.1:11434",
            "model": "lfm3-vl:latest",
        })
        self.assertTrue(result["ok"], result)
        env_text = self.env_file.read_text(encoding="utf-8")
        self.assertIn("OLLAMA_BASE_URL=http://127.0.0.1:11434", env_text)
        self.assertIn("OLLAMA_MODEL=lfm3-vl:latest", env_text)

    def test_set_ollama_rejects_invalid_url(self):
        result = settings.handle("setOllama", {
            "base_url": "localhost:11434",
            "model": "lfm3-vl:latest",
        })
        self.assertFalse(result["ok"])

    def test_ai_routing_persists_only_installed_ollama_models(self):
        local = {"connected": True, "models": [{"name": "qwen3:4b"}]}
        with patch.object(settings, "get_ollama", return_value=local):
            saved = settings.handle("setAIRouting", {
                "mode": "automatic", "gemini_model": "gemini-2.5-flash",
                "ollama_model": "qwen3:4b",
            })
            rejected = settings.handle("setAIRouting", {
                "mode": "automatic", "ollama_model": "not-installed",
            })
        self.assertTrue(saved["ok"], saved)
        self.assertFalse(rejected["ok"])
        stored = self.cm.load_api_keys()["ai_routing_preferences"]
        self.assertEqual(stored["ollama_model"], "qwen3:4b")
        self.assertNotIn("api_key", json.dumps(stored))

    def test_ai_routing_can_save_preference_while_ollama_server_is_offline(self):
        with patch.object(settings, "get_ollama",
                          return_value={"connected": False, "models": []}):
            result = settings.handle("setAIRouting", {
                "mode": "automatic", "ollama_model": "local-model",
            })
        self.assertTrue(result["ok"], result)
        self.assertEqual(
            self.cm.load_api_keys()["ai_routing_preferences"]["ollama_model"],
            "local-model")

    def test_nvidia_routing_requires_a_saved_key(self):
        with patch.object(secrets, "has", return_value=False):
            rejected = settings.handle("setAIRouting", {"mode": "nvidia"})
        self.assertFalse(rejected["ok"])
        self.assertIn("Save an NVIDIA API key", rejected["error"])

        with patch.object(secrets, "has", return_value=True):
            saved = settings.handle("setAIRouting", {
                "mode": "nvidia", "nvidia_model": "nvidia/test-model"})
        self.assertTrue(saved["ok"], saved)
        self.assertEqual(saved["data"]["mode"], "nvidia")

    def test_desktop_preferences_validate_and_round_trip(self):
        result = settings.handle("setDesktop", {
            "reduced_motion": True, "animations_paused": True,
            "close_behavior": "tray",
        })
        self.assertTrue(result["ok"], result)
        self.assertEqual(settings.handle("getDesktop")["data"], {
            "reduced_motion": True, "animations_paused": True,
            "close_behavior": "tray",
        })
        invalid = settings.handle("setDesktop", {"close_behavior": "exit"})
        self.assertFalse(invalid["ok"])

    def test_handler_exception_is_captured(self):
        with patch.object(settings, "list_plugins", side_effect=RuntimeError("boom")):
            result = settings.handle("listPlugins")
        self.assertFalse(result["ok"])
        self.assertIn("boom", result["error"])

    # ── Secrets ─────────────────────────────────────────────────────────────

    def test_get_secrets_never_includes_a_value(self):
        settings.handle("setSecret", {"field": "gemini_api_key", "value": "sk-super-secret-123"})
        result = settings.handle("getSecrets")
        self.assertTrue(result["ok"])
        dumped = json.dumps(result)
        self.assertNotIn("sk-super-secret-123", dumped)
        row = next(k for k in result["data"]["keys"] if k["field"] == "gemini_api_key")
        self.assertTrue(row["set"])

    def test_set_secret_writes_env_and_verifies(self):
        result = settings.handle("setSecret", {"field": "tmdb_api_key", "value": "abc123"})
        self.assertTrue(result["ok"], result)
        self.assertIn("TMDB_API_KEY=abc123", self.env_file.read_text(encoding="utf-8"))
        # And the tracked config stays free of it.
        self.assertNotIn("tmdb", self.config_file.read_text(encoding="utf-8"))

    def test_blank_value_is_refused_not_applied(self):
        settings.handle("setSecret", {"field": "tmdb_api_key", "value": "abc123"})
        result = settings.handle("setSecret", {"field": "tmdb_api_key", "value": "   "})
        self.assertFalse(result["ok"])
        self.assertEqual(secrets.get("tmdb_api_key"), "abc123")   # untouched

    def test_clear_secret_is_explicit(self):
        settings.handle("setSecret", {"field": "tmdb_api_key", "value": "abc123"})
        result = settings.handle("clearSecret", {"field": "tmdb_api_key"})
        self.assertTrue(result["ok"])
        self.assertEqual(secrets.get("tmdb_api_key"), "")

    def test_unknown_field_is_rejected(self):
        result = settings.handle("setSecret", {"field": "not_a_key", "value": "x"})
        self.assertFalse(result["ok"])

    def test_newline_injection_is_rejected(self):
        result = settings.handle("setSecret",
                                 {"field": "tmdb_api_key", "value": "a\nGEMINI_API_KEY=evil"})
        self.assertFalse(result["ok"])

    def test_move_legacy_secrets(self):
        self.config_file.write_text(json.dumps({"gemini_api_key": "legacy-key"}), encoding="utf-8")
        result = settings.handle("moveLegacy")
        self.assertTrue(result["ok"])
        self.assertEqual(result["data"]["moved"], 1)
        self.assertIn("GEMINI_API_KEY=legacy-key", self.env_file.read_text(encoding="utf-8"))
        self.assertNotIn("legacy-key", self.config_file.read_text(encoding="utf-8"))

    # ── Preferences ─────────────────────────────────────────────────────────

    def test_save_prefs_rejects_an_unknown_voice(self):
        result = settings.handle("savePrefs", {"voice_name": "Ultron"})
        self.assertFalse(result["ok"])
        self.assertIn("Unknown voice", result["error"])

    def test_save_prefs_applies_a_known_voice(self):
        result = settings.handle("savePrefs", {"voice_name": "Kore"})
        self.assertTrue(result["ok"], result)
        self.assertIn("voice", result["data"]["changed"])
        self.assertEqual(self.cm.get_voice(), "Kore")

    def test_save_prefs_persists_identity(self):
        result = settings.handle("savePrefs", {"assistant_name": "FRIDAY", "user_name": "Boss"})
        self.assertTrue(result["ok"], result)
        self.assertEqual(self.cm.get_assistant_name(), "FRIDAY")
        self.assertEqual(self.cm.get_user_name(), "Boss")

    # ── Permissions ─────────────────────────────────────────────────────────

    def test_set_permission_re_arms_the_live_table(self):
        result = settings.handle("setPermission", {"tool": "file_controller", "profile": "confirm"})
        self.assertTrue(result["ok"], result)
        self.assertTrue(tool_permissions.needs_confirm("file_controller"))

    def test_irreversible_tool_cannot_be_lowered(self):
        result = settings.handle("setPermission", {"tool": "shutdown", "profile": "auto"})
        self.assertFalse(result["ok"])
        self.assertIn("confirm-gated", result["error"])
        self.assertEqual(tool_permissions.profile_for("shutdown"), "confirm")

    def test_invalid_profile_is_rejected(self):
        result = settings.handle("setPermission", {"tool": "file_controller", "profile": "yolo"})
        self.assertFalse(result["ok"])

    def test_default_profile(self):
        result = settings.handle("setDefaultPermission", {"profile": "deny"})
        self.assertTrue(result["ok"])
        self.assertTrue(tool_permissions.is_denied("some_unlisted_tool"))

    # ── Autonomy ────────────────────────────────────────────────────────────

    def test_every_autonomy_behaviour_can_be_switched_off(self):
        data = settings.handle("getAutonomy")["data"]["behaviours"]
        self.assertGreaterEqual(len(data), 5)
        for behaviour in data:
            if behaviour["key"] == "autostart_boot":
                continue                      # touches the real OS registration
            result = settings.handle("setAutonomy",
                                     {"key": behaviour["key"], "enabled": False})
            self.assertTrue(result["ok"], result)
            self.assertFalse(result["enabled"])

    def test_unknown_behaviour_is_rejected(self):
        result = settings.handle("setAutonomy", {"key": "world_domination", "enabled": True})
        self.assertFalse(result["ok"])

    # ── Plugins ─────────────────────────────────────────────────────────────

    def test_plugin_toggle_persists(self):
        (self.root / "plugins" / "demo_plugin.py").write_text("", encoding="utf-8")
        result = settings.handle("setPlugin", {"name": "demo_plugin", "enabled": False})
        self.assertTrue(result["ok"], result)
        self.assertFalse(self.cm.get_plugin_enabled("demo_plugin"))

    def test_invalid_plugin_name_is_rejected(self):
        result = settings.handle("setPlugin", {"name": "../evil", "enabled": True})
        self.assertFalse(result["ok"])

    def test_list_plugins_flags_a_file_that_is_missing(self):
        data = settings.handle("listPlugins")["data"]
        ledger_names = {c.name for c in __import__(
            "jarvis.core.registry", fromlist=["cached"]).cached().plugins()}
        self.assertTrue(set(data["missing"]).issubset(ledger_names))

    # ── Overview ────────────────────────────────────────────────────────────

    def test_overview_is_complete_and_json_safe(self):
        result = settings.handle("overview")
        self.assertTrue(result["ok"], result)
        payload = result["data"]
        json.dumps(payload)
        for key in ("profile", "secrets", "plugins", "permissions", "autonomy",
                    "capabilities", "health"):
            self.assertIn(key, payload)

    def test_overview_never_leaks_a_key(self):
        settings.handle("setSecret", {"field": "gemini_api_key", "value": "AIzaLEAKME"})
        payload = settings.handle("overview")
        self.assertNotIn("AIzaLEAKME", json.dumps(payload))


if __name__ == "__main__":
    unittest.main()
