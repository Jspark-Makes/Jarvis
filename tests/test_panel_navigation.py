"""Regression tests for opening HUD panels without voice/tool routing."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HUD = ROOT / "web_ui" / "index.html"


class PanelNavigationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = HUD.read_text(encoding="utf-8")

    def test_home_controls_expose_panel_selector(self):
        self.assertIn('id="homePanelNavigator"', self.source)
        self.assertIn('aria-label="Open a JARVIS panel"', self.source)
        self.assertIn("homePanelNavigator.addEventListener('change'", self.source)

    def test_selector_includes_all_views_and_overlay_panels(self):
        self.assertIn("Object.keys(views)", self.source)
        self.assertIn(".map(key => `<option value=\"${key}\">", self.source)
        for target in (
            "modal:settingsOverlay",
            "modal:pluginsOverlay",
            "modal:remoteOverlay",
        ):
            with self.subTest(target=target):
                self.assertIn(target, self.source)

    def test_panel_list_excludes_stub_and_duplicate_panels(self):
        start = self.source.index("  const views = {")
        end = self.source.index("\n  };", start)
        view_definitions = self.source[start:end]
        for removed in ("integrations", "social", "character", "system"):
            with self.subTest(panel=removed):
                self.assertIsNone(
                    re.search(rf"^\s+{removed}: \[", view_definitions, re.MULTILINE)
                )
        for retained in (
            "tasks", "calendar", "projects", "memory", "monitor",
            "games", "quakes", "diskmap", "netradar", "mind", "study",
        ):
            with self.subTest(panel=retained):
                self.assertIsNotNone(
                    re.search(rf"^\s+{retained}: \[", view_definitions, re.MULTILINE)
                )

    def test_removed_panel_names_still_route_to_relevant_destinations(self):
        for alias in (
            "integrations:'pluginsOverlay'",
            "character:'settingsOverlay'",
            "identity:'settingsOverlay'",
            "'social':'chat'",
            "'system':'monitor'",
        ):
            with self.subTest(alias=alias):
                self.assertIn(alias, self.source)

    def test_voice_names_open_modal_panels(self):
        for alias in (
            "settings:'settingsOverlay'",
            "plugins:'pluginsOverlay'",
            "'plugin manager':'pluginsOverlay'",
            "remote:'remoteOverlay'",
            "'remote control':'remoteOverlay'",
        ):
            with self.subTest(alias=alias):
                self.assertIn(alias, self.source)


if __name__ == "__main__":
    unittest.main()
