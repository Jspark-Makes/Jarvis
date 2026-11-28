"""Tests for the voice-dictation compiler (core/voice_code.py).

No model calls: these pin the parts that must be right regardless of what the
model returns - filler removal, prompt rules, and output cleaning.
"""
from __future__ import annotations

import unittest

from core import voice_code as vc


class FillerTests(unittest.TestCase):
    def test_removes_filler_words(self):
        out = vc.strip_filler("uh, so basically I want a function that, um, adds two numbers")
        # Whole words only: "um" is a substring of "numbers", so a plain
        # assertNotIn would fail on correct output.
        import re
        for word in ("uh", "um", "basically"):
            self.assertIsNone(re.search(rf"\b{word}\b", out, re.IGNORECASE), out)
        self.assertIn("adds two numbers", out)

    def test_keeps_identifiers_that_contain_filler(self):
        # Whole-word matching only: these are real names, not filler.
        for ident in ("like_count", "actually_valid", "user_um_field", "sort_of_key"):
            self.assertEqual(vc.strip_filler(ident), ident)

    def test_removes_stray_punctuation_left_by_filler(self):
        out = vc.strip_filler("uh, so I want, um, a list")
        self.assertFalse(out.startswith(","), out)
        self.assertNotIn(",,", out)

    def test_spoken_punctuation_becomes_symbols(self):
        self.assertIn(",", vc.strip_filler("a comma b"))
        self.assertIn("\n", vc.strip_filler("a new line b"))

    def test_empty_input_is_safe(self):
        self.assertEqual(vc.strip_filler(""), "")
        self.assertEqual(vc.strip_filler(None), "")


class PromptTests(unittest.TestCase):
    def test_compile_prompt_demands_code_only(self):
        p = vc.build_prompt("make a thing", mode="compile")
        self.assertIn("Output ONLY the resulting code", p)
        self.assertIn("make a thing", p)

    def test_architect_prompt_asks_for_structure_and_edge_cases(self):
        p = vc.build_prompt("big feature", mode="architect")
        self.assertIn("edge cases", p)
        self.assertIn("modular", p)

    def test_language_is_carried_into_the_prompt(self):
        self.assertIn("typescript", vc.build_prompt("x", language="typescript"))

    def test_unknown_mode_falls_back_to_compile(self):
        # A misheard word must not lose the dictation.
        self.assertIn("Output ONLY the resulting code",
                      vc.build_prompt("x", mode="nonsense"))


class OutputTests(unittest.TestCase):
    def test_strips_markdown_fences(self):
        self.assertEqual(vc.clean_output("```python\ndef f():\n    return 1\n```"),
                         "def f():\n    return 1")

    def test_strips_leading_chatter(self):
        out = vc.clean_output("Here is your code:\n\ndef f():\n    return 1")
        self.assertTrue(out.startswith("def f()"), out)

    def test_plain_code_is_unchanged(self):
        self.assertEqual(vc.clean_output("x = 1"), "x = 1")

    def test_empty_output_is_empty(self):
        self.assertEqual(vc.clean_output(""), "")


if __name__ == "__main__":
    unittest.main()
