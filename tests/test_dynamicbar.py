from pathlib import Path
import importlib.util
import unittest

from jarvis.backend.api import DesktopAPI


ROOT = Path(__file__).resolve().parents[1]


class DynamicBarTests(unittest.TestCase):
    def test_removed_desktop_ui_has_no_active_package_or_entry_page(self):
        self.assertIsNone(importlib.util.find_spec("jarvis.ui.nexus"))
        self.assertFalse((ROOT / "web_ui" / "index.html").exists())
        for page in ("dashboard.html", "companion.html", "neo-bridge.js"):
            self.assertTrue((ROOT / "jarvis" / "ui" / "dynamicbar" / page).is_file())
        self.assertFalse((ROOT / "jarvis" / "ui" / "dynamicbar" / "bar.html").exists())

    def test_dynamicbar_has_the_feature_tabs(self):
        dashboard = (ROOT / "jarvis" / "ui" / "dynamicbar" / "dashboard.html").read_text(
            encoding="utf-8")
        companion = (ROOT / "jarvis" / "ui" / "dynamicbar" / "companion.html").read_text(
            encoding="utf-8")
        bridge = (ROOT / "jarvis" / "ui" / "dynamicbar" / "neo-bridge.js").read_text(
            encoding="utf-8")
        self.assertIn('id="app"', dashboard)
        self.assertIn('id="neo"', companion)
        self.assertIn("request('chat.send'", bridge)
        self.assertIn("request('telemetry'", bridge)
        self.assertNotIn("preview reply", dashboard.lower())
        self.assertNotIn("preview reply", companion.lower())

    def test_dynamicbar_uses_a_readable_default_floating_size(self):
        source = (ROOT / "jarvis" / "ui" / "dynamicbar" / "window.py").read_text(
            encoding="utf-8")
        self.assertIn('DynamicBarWindow("companion.html", True', source)
        self.assertIn('DynamicBarWindow("dashboard.html", False', source)
        self.assertIn("BAR_WIDTH = 540", source)
        self.assertIn("BAR_HEIGHT = 96", source)
        self.assertIn("EXPANDED_HEIGHT = 720", source)

    def test_system_controls_reject_out_of_range_values(self):
        api = DesktopAPI.__new__(DesktopAPI)
        self.assertFalse(api.route("system.audio.set", {"volume": 101})["ok"])
        self.assertFalse(api.route("system.brightness.set", {"brightness": -1})["ok"])


if __name__ == "__main__":
    unittest.main()
