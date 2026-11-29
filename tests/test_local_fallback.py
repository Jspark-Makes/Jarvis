from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from core import local_fallback


class OllamaFallbackTests(unittest.TestCase):
    def tearDown(self):
        local_fallback._ACTIVE_BASE = ""
        local_fallback._ACTIVE_MODEL = ""

    def test_startup_discovers_an_already_installed_model(self):
        with patch.object(local_fallback, "_models_at",
                          side_effect=[(), ("lfm3-vl:latest",)]), \
                patch.object(local_fallback, "_start_ollama", return_value=True), \
                patch.object(local_fallback.time, "sleep"):
            self.assertEqual(local_fallback.ensure_ollama(wait_seconds=1),
                             ("lfm3-vl:latest",))

    def test_stale_model_preference_falls_back_to_an_installed_model(self):
        with patch.object(local_fallback, "_config",
                          return_value=(local_fallback._DEFAULT_BASE, "missing-model")), \
                patch.object(local_fallback, "ensure_ollama",
                             return_value=("lfm3-vl:latest",)):
            self.assertTrue(local_fallback.is_available())
        self.assertEqual(local_fallback._ACTIVE_MODEL, "lfm3-vl:latest")

    def test_chat_uses_the_discovered_model_and_returns_real_text(self):
        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self):
                return b'{"message":{"content":"Here is the answer."}}'

        captured = {}

        def urlopen(request, **_kwargs):
            captured.update(json.loads(request.data.decode("utf-8")))
            return Response()

        local_fallback._ACTIVE_BASE = local_fallback._DEFAULT_BASE
        local_fallback._ACTIVE_MODEL = "lfm3-vl:latest"
        with patch.object(local_fallback, "_config",
                          return_value=(local_fallback._DEFAULT_BASE, "")), \
                patch("core.local_fallback.urllib.request.urlopen", side_effect=urlopen):
            result = local_fallback.complete_with_tools("hello", [])

        self.assertEqual(result, {"type": "text", "text": "Here is the answer."})
        self.assertEqual(captured["model"], "lfm3-vl:latest")


if __name__ == "__main__":
    unittest.main()
