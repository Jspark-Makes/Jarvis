from __future__ import annotations

import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
NEXUS = ROOT / "jarvis" / "ui" / "nexus"


class NexusHomeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = (NEXUS / "index.html").read_text(encoding="utf-8")

    def test_navigation_and_home_actions_target_real_pages(self) -> None:
        pages = set(re.findall(r'<div class="page(?: on)?" id="page-([^"]+)"', self.html))
        navigation = set(re.findall(r'<a data-page="([^"]+)"', self.html))
        quick_actions = set(re.findall(r'data-home-page="([^"]+)"', self.html))
        self.assertTrue(navigation)
        self.assertTrue(quick_actions)
        self.assertLessEqual(navigation | quick_actions, pages)

    def test_reference_command_dock_uses_the_real_chat_sender(self) -> None:
        self.assertIn('id="commandDock"', self.html)
        self.assertIn('id="commandInput"', self.html)
        self.assertIn('activate("chat");$("#chatInput").value=text;sendChat()', self.html)
        self.assertNotIn('id="island"', self.html)
        self.assertNotIn('id="homeCommandForm"', self.html)

    def test_morning_briefing_action_uses_live_chat_tools(self) -> None:
        self.assertIn('data-home-briefing', self.html)
        self.assertIn('activate("chat")', self.html)
        self.assertIn('sendChat()', self.html)
        self.assertIn('never invent current information', self.html)

    def test_reference_actions_use_live_voice_gesture_and_companion_controls(self) -> None:
        self.assertIn('method:"ui.gestures"', self.html)
        self.assertIn('method:"ui.tray"', self.html)
        self.assertIn('method:"ui.exit"', self.html)
        bridge = (NEXUS / "window.py").read_text(encoding="utf-8")
        for method in ("ui.gestures", "ui.tray", "ui.exit"):
            self.assertIn(f'"{method}"', bridge)

    def test_gesture_camera_state_is_reported_and_shown_only_when_active(self) -> None:
        launcher = (ROOT / "launcher" / "radial.py").read_text(encoding="utf-8")
        self.assertIn('push("gesture.status"', launcher)
        self.assertIn('case "gesture.status"', self.html)
        self.assertIn('chip ok gesture-chip', self.html)

    def test_music_player_can_be_selected_as_vynex_or_spotify(self) -> None:
        self.assertIn('id="musicPlayer"', self.html)
        self.assertIn('<option value="spotify">Spotify · desktop controls</option>', self.html)
        self.assertIn('music_player:provider', self.html)

    def test_floating_reference_tabs_and_chat_are_wired(self) -> None:
        qml = (NEXUS / "island.qml").read_text(encoding="utf-8")
        for label in ("CHAT", "VOICE", "SYSTEM", "APPS", "FILES",
                      "GESTURES", "MEMORY", "SKILLS", "SETTINGS", "ACTIVITY"):
            self.assertIn(f'label: "{label}"', qml)
        self.assertIn('visible: (root.mode === 1 || root.expanded)', qml)
        self.assertIn("function submitGlance()", qml)
        self.assertIn("py.sendChat(message)", qml)

    def test_reference_dashboard_uses_compact_feature_rail(self) -> None:
        css = (NEXUS / "theme.css").read_text(encoding="utf-8")
        self.assertIn("grid-template-columns:88px minmax(0,1fr)", css)
        self.assertIn(".home-quick-actions", css)
        self.assertIn("#page-home .hero", css)

    def test_new_icon_is_used_by_the_window_companion_and_installer(self) -> None:
        self.assertTrue((NEXUS / "assets" / "neo-icon.png").is_file())
        self.assertTrue((ROOT / "config" / "neo.ico").is_file())
        for source in ("window.py", "island.py"):
            text = (NEXUS / source).read_text(encoding="utf-8")
            self.assertIn('assets" / "neo-icon.png', text)
        qml = (NEXUS / "island.qml").read_text(encoding="utf-8")
        self.assertIn('assets/neo-icon.png', qml)
        self.assertIn('icon=str(root / "config" / "neo.ico")',
                      (ROOT / "Jarvis.spec").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
