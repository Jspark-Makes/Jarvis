import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import personality


class PersonalityTests(unittest.TestCase):
    def test_saved_style_is_bounded_and_applied_to_prompt(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "personality.json"
            with patch.object(personality, "_PATH", path):
                saved = personality.save_settings({
                    "preset": "technical", "length": 101,
                    "formality": 60, "humor": 3, "proactivity": 40,
                    "speech_rate": 150,
                })
                self.assertTrue(saved["ok"])
                self.assertEqual(saved["length"], 100)
                self.assertEqual(saved["speech_rate"], 130)
                prompt = personality.apply("base prompt")
                self.assertIn("honest progress", prompt)
                self.assertIn("technically capable", prompt)

    def test_unknown_preset_is_rejected(self):
        self.assertFalse(personality.save_settings({"preset": "unrestricted"})["ok"])

    def test_offline_speech_rate_is_bounded_and_persisted(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "personality.json"
            with patch.object(personality, "_PATH", path):
                saved = personality.save_settings({
                    "preset": "minimal", "speech_rate": 40})
                self.assertTrue(saved["ok"])
                self.assertEqual(saved["speech_rate"], 70)
                self.assertEqual(personality.get_settings()["speech_rate"], 70)


if __name__ == "__main__":
    unittest.main()
