import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import update_manager


class UpdateManagerTests(unittest.TestCase):
    def test_semantic_version_order_and_rejection(self):
        self.assertGreater(update_manager._version_key("1.2.0"),
                           update_manager._version_key("1.1.9"))
        self.assertGreater(update_manager._version_key("1.2.0"),
                           update_manager._version_key("1.2.0-beta.1"))
        with self.assertRaises(ValueError):
            update_manager._version_key("latest")

    def test_channel_preferences_are_validated_and_local(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config" / "update.json"
            with patch.object(update_manager, "_CONFIG", path):
                self.assertFalse(update_manager.save_settings("unsafe", True)["ok"])
                result = update_manager.save_settings("beta", False)
                self.assertTrue(result["ok"])
                self.assertEqual(result["channel"], "beta")
                self.assertFalse(result["auto_check"])


if __name__ == "__main__":
    unittest.main()
