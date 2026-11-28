"""Tests for direct goodbye-to-close intent detection."""

from __future__ import annotations

import unittest

from core.exit_intent import is_goodbye_request


class ExitIntentTests(unittest.TestCase):
    def test_common_goodbye_commands_are_recognized(self):
        for phrase in (
            "bye",
            "Goodbye!",
            "goodbye Jarvis",
            "Jarvis, bye!",
            "hey Jarvis, good night",
            "see you later",
            "that's all",
            "I'm leaving.",
            "close Jarvis",
        ):
            with self.subTest(phrase=phrase):
                self.assertTrue(is_goodbye_request(phrase))

    def test_casual_mentions_do_not_close_the_app(self):
        for phrase in (
            "say bye to my friend",
            "goodbye message for Sam",
            "bye the way, check the weather",
            "I might leave later",
            "",
        ):
            with self.subTest(phrase=phrase):
                self.assertFalse(is_goodbye_request(phrase))


if __name__ == "__main__":
    unittest.main()
