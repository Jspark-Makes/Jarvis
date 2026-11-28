from __future__ import annotations

import unittest
from pathlib import Path

from core.log_classify import classify_log_entry as _classify_log_entry


ROOT = Path(__file__).resolve().parent.parent
HUD = ROOT / "web_ui" / "index.html"
CHAT_TAKEOVER = ROOT / "plugins" / "chat_takeover.py"


class ChatPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = HUD.read_text(encoding="utf-8")

    def test_user_and_assistant_transcripts_are_classified_as_chat(self):
        self.assertEqual(
            _classify_log_entry("You: Hello there."),
            ("USER", "user", "Hello there."),
        )
        self.assertEqual(
            _classify_log_entry("User: What time is it?"),
            ("USER", "user", "What time is it?"),
        )
        self.assertEqual(
            _classify_log_entry("JARVIS: Good evening."),
            ("JARVIS", "ai", "Good evening."),
        )

    def test_custom_assistant_name_is_classified_as_assistant(self):
        self.assertEqual(
            _classify_log_entry("Friday: Ready when you are.", "Friday"),
            ("FRIDAY", "ai", "Ready when you are."),
        )

    def test_automated_chat_replies_are_visible_as_assistant_messages(self):
        self.assertEqual(
            _classify_log_entry("CHAT_SENT: Here is the link https://example.com"),
            ("JARVIS", "ai", "Here is the link https://example.com"),
        )

    def test_system_and_error_entries_remain_out_of_conversation(self):
        self.assertEqual(
            _classify_log_entry("SYS: Connected."),
            ("SYS", "", "Connected."),
        )
        self.assertEqual(
            _classify_log_entry("ERR: Network unavailable."),
            ("ERR", "err", "Network unavailable."),
        )

    def test_chat_panel_exposes_search_modes_and_clear_view(self):
        for expected in (
            'id="chatSearch"',
            'data-log-mode="conversation"',
            'data-log-mode="activity"',
            'data-log-mode="all"',
            'id="clearChatView"',
            'id="chatMessageCount"',
            "MAX_RENDERED_LOG_ROWS = 400",
            "chat-message",
            "row.dataset.kind = kind",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, self.source)

    def test_clear_view_removes_displayed_chat_without_resetting_session(self):
        self.assertIn("#log .log-line.chat-message", self.source)
        self.assertIn("chatSearch.value = '';", self.source)
        self.assertNotIn("sendPy('resetSession'", self.source)

    def test_chat_takeover_logs_exact_successfully_sent_messages(self):
        source = CHAT_TAKEOVER.read_text(encoding="utf-8")
        self.assertIn('for part in sent:', source)
        self.assertIn('_log(f"CHAT_SENT: {part}")', source)


if __name__ == "__main__":
    unittest.main()
