import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from jarvis.ui.nexus.service import NexusAPI
from jarvis.ui.nexus.window import NexusUI


class FeedbackRouteTests(unittest.TestCase):
    def test_feedback_is_redacted_and_saved_locally(self):
        with TemporaryDirectory() as folder:
            with patch("core.paths.USER_DATA_DIR", Path(folder)):
                api = object.__new__(NexusAPI)
                result = api.route("feedback.submit", {
                    "message": "Please add a useful feature to Neo."
                })
            self.assertTrue(result["ok"], result)
            saved = Path(folder, "feedback", "feedback.jsonl").read_text(
                encoding="utf-8"
            )
            record = json.loads(saved)
            self.assertEqual(record["message"], "Please add a useful feature to Neo.")
            self.assertIn("created_at", record)

    def test_feedback_is_queued_to_configured_email_reporter(self):
        with TemporaryDirectory() as folder, \
                patch("core.paths.USER_DATA_DIR", Path(folder)), \
                patch("core.selfcheck.email_reporter.enqueue") as enqueue:
            api = object.__new__(NexusAPI)
            result = api.route("feedback.submit", {
                "message": "Please add voice controls."
            })
        self.assertTrue(result["ok"])
        self.assertIn("queued for email", result["message"])
        event = enqueue.call_args.args[0]
        self.assertEqual(event["component"], "feedback")
        self.assertEqual(event["message"], "Please add voice controls.")

    def test_short_feedback_is_rejected_without_a_file(self):
        with TemporaryDirectory() as folder:
            with patch("core.paths.USER_DATA_DIR", Path(folder)):
                api = object.__new__(NexusAPI)
                result = api.route("feedback.submit", {"message": "ok"})
            self.assertFalse(result["ok"])
            self.assertFalse(Path(folder, "feedback", "feedback.jsonl").exists())


class ErrorAndOfflineStatusTests(unittest.TestCase):
    def test_visible_error_log_is_sent_to_background_error_recorder(self):
        api = Mock()
        log_signal = Mock()
        window = type("Window", (), {"api": api, "logSig": log_signal})()
        ui = object.__new__(NexusUI)
        ui._win = window

        ui.write_log("ERR: Gemini connection failed")

        log_signal.emit.assert_called_once_with("ERR: Gemini connection failed")
        api.submit.assert_called_once()
        self.assertEqual(api.submit.call_args.args[0], "runtime.error")

    def test_feedback_errors_are_recorded_by_monitor(self):
        api = object.__new__(NexusAPI)
        event = {"error_id": "safe-id"}
        with patch("core.selfcheck.monitor.record_error", return_value=event) as record:
            result = api.route("runtime.error", {"message": "ERR: speaker failed"})
        self.assertTrue(result["ok"])
        self.assertEqual(result["error_id"], "safe-id")
        record.assert_called_once_with(
            "ERR: speaker failed", component="neo.ui", severity="high"
        )

    def test_offline_voice_status_does_not_claim_ollama_is_ready(self):
        api = object.__new__(NexusAPI)
        with patch("core.local_voice.readiness", return_value=""), \
                patch("core.local_fallback.is_available", return_value=False), \
                patch("memory.config_manager.load_api_keys", return_value={}):
            result = api.route("voice.local.status", {})
        self.assertFalse(result["ok"])
        self.assertTrue(result["speech_ready"])
        self.assertFalse(result["model_ready"])
        self.assertIn("Ollama is not running", result["error"])

    def test_offline_voice_failure_can_speak_its_setup_message(self):
        api = object.__new__(NexusAPI)
        events = []
        api._push = lambda event, data: events.append((event, data))
        with patch("core.local_voice.readiness", return_value=""), \
                patch("core.local_fallback.is_available", return_value=False):
            result = api._start_local_voice()
        self.assertFalse(result["ok"])
        self.assertIn("Ollama is not running", result["error"])
        self.assertTrue(any(name == "voice.local.speak" for name, _data in events))


if __name__ == "__main__":
    unittest.main()
