from __future__ import annotations

import unittest
from unittest.mock import Mock, patch

from actions import assistant_intro


class AssistantIntroTests(unittest.TestCase):
    def test_introduction_uses_configured_name_and_shows_capability_examples(self):
        player = Mock()
        with patch.object(assistant_intro, "get_assistant_name", return_value="Athena"):
            result = assistant_intro.introduce({}, player)

        self.assertIn("I'm Athena", result)
        self.assertIn("Find today's headlines", result)
        self.assertIn("Summarize this file", result)
        self.assertIn("Create an image of a cat", result)
        player.show_content.assert_called_once_with("MEET Athena", result)

    def test_introduction_addresses_the_provided_name(self):
        with patch.object(assistant_intro, "get_assistant_name", return_value="JARVIS"):
            result = assistant_intro.introduce({"name": "  Alex   Morgan "})

        self.assertTrue(result.startswith("Hello, Alex Morgan. I'm JARVIS"))

    def test_long_names_are_bounded_and_examples_are_not_executed(self):
        with patch.object(assistant_intro, "get_assistant_name", return_value="JARVIS"):
            result = assistant_intro.introduce({"name": "A" * 100})

        self.assertTrue(result.startswith(f"Hello, {'A' * 80}."))
        self.assertIn("For example, you can say", result)


if __name__ == "__main__":
    unittest.main()
