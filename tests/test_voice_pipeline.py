"""Tests for the LOCAL half of the voice pipeline (capabilities C1, C6).

The socket itself needs a live session; these cover the parts that run on this
machine and that have silently broken before:

  * the noise gate's calibration / hangover / close behaviour;
  * the reconnect classifiers deciding retry vs stop;
  * the voice-switch path keeping or dropping context appropriately.

`scripts/verify_voice.py` covers the connect-configuration half and can also
open a real session with --live.
"""
from __future__ import annotations

import asyncio
import sys
import time
import types
import unittest
from unittest.mock import Mock, patch

import numpy as np

from core import audio_pipeline, noise_gate, reconnect
from core import local_voice


class LocalVoskModelTests(unittest.TestCase):
    def test_bundled_model_is_selected_without_user_configuration(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as root:
            expected = Path(root) / "models" / "vosk-model-small-en-us-0.15"
            expected.mkdir(parents=True)
            self.assertEqual(
                local_voice.resolve_vosk_model_path("", Path(root)), expected)

    def test_valid_custom_model_overrides_bundled_model(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as root:
            root = Path(root)
            bundled = root / "models" / "vosk-model-small-en-us-0.15"
            bundled.mkdir(parents=True)
            custom = root / "custom-vosk"
            custom.mkdir()
            self.assertEqual(
                local_voice.resolve_vosk_model_path(str(custom), root), custom)

    def test_model_is_loaded_once_and_reused_between_turns(self):
        local_voice._load_vosk_model.cache_clear()
        self.addCleanup(local_voice._load_vosk_model.cache_clear)
        model = object()
        vosk = types.ModuleType("vosk")
        vosk.Model = Mock(return_value=model)
        with patch.dict(sys.modules, {"vosk": vosk}):
            first = local_voice._load_vosk_model("C:/models/en")
            second = local_voice._load_vosk_model("C:/models/en")
        self.assertIs(first, second)
        vosk.Model.assert_called_once_with("C:/models/en")


def _quiet(n=1600, seed=7):
    return np.random.default_rng(seed).normal(0, 6, n).astype("int16")


def _speech(n=1600):
    return (np.sin(np.linspace(0, 2 * np.pi * 220, n)) * 9000).astype("int16")


class NoiseGateTests(unittest.TestCase):
    def setUp(self):
        noise_gate.reset()
        noise_gate.configure(enabled=True)
        self.addCleanup(noise_gate.reset)

    def test_calibration_is_permissive(self):
        """The first 1.5 s must never drop the user's opening sentence."""
        forwarded = [noise_gate.process(_quiet()) for _ in range(noise_gate._CALIBRATE_FRAMES)]
        self.assertTrue(all(forwarded))

    def test_calibrated_gate_rejects_steady_room_noise(self):
        for _ in range(noise_gate._CALIBRATE_FRAMES):
            noise_gate.process(_quiet())
        forwarded = sum(1 for _ in range(40) if noise_gate.process(_quiet()))
        self.assertEqual(forwarded, 0, noise_gate.status())

    def test_speech_opens_the_gate(self):
        for _ in range(noise_gate._CALIBRATE_FRAMES):
            noise_gate.process(_quiet())
        self.assertTrue(any(noise_gate.process(_speech()) for _ in range(4)))

    def test_hangover_keeps_word_gaps_open_then_closes(self):
        for _ in range(noise_gate._CALIBRATE_FRAMES):
            noise_gate.process(_quiet())
        for _ in range(4):
            noise_gate.process(_speech())
        held = sum(1 for _ in range(6) if noise_gate.process(_quiet()))
        self.assertGreater(held, 0, "the tail of a sentence must not be chopped")

        time.sleep(noise_gate._HANGOVER_SECS + 0.08)
        after = sum(1 for _ in range(10) if noise_gate.process(_quiet()))
        self.assertEqual(after, 0)

    def test_disabled_gate_forwards_everything(self):
        for _ in range(noise_gate._CALIBRATE_FRAMES):
            noise_gate.process(_quiet())
        noise_gate.configure(enabled=False)
        self.assertTrue(all(noise_gate.process(_quiet()) for _ in range(20)))

    def test_gate_fails_open_on_bad_input(self):
        """A gate error must never mute the microphone."""
        self.assertTrue(noise_gate.process(None))
        self.assertTrue(noise_gate.process("not audio"))

    def test_status_reports_counters(self):
        for _ in range(noise_gate._CALIBRATE_FRAMES + 5):
            noise_gate.process(_quiet())
        status = noise_gate.status()
        self.assertIn("noise_floor", status)
        self.assertTrue(status["calibrated"])
        self.assertGreater(status["forwarded"], 0)


class ReconnectClassifierTests(unittest.TestCase):
    def test_transient_drops_are_retried(self):
        for text in ("1011 Internal error occurred", "1006 abnormal closure",
                     "connection reset", "no close frame received"):
            self.assertTrue(reconnect.is_transient_disconnect(Exception(text)), text)
            self.assertTrue(reconnect.is_transient_disconnect(ConnectionResetError("WinError 1236")))

    def test_permanent_errors_are_not_retried(self):
        for text in ("1007 API key not valid", "400 INVALID_ARGUMENT"):
            self.assertFalse(reconnect.is_transient_disconnect(Exception(text)), text)

    def test_generic_unhandled_group_is_not_mistaken_for_bad_resume_handle(self):
        error = ExceptionGroup(
            "TaskGroup",
            [Exception("1007 None. Request contains an invalid argument.")],
        )
        self.assertFalse(reconnect.is_resume_handle_rejection(
            error, resumed_with_handle=False, handle_refreshed=True
        ))
        self.assertFalse(reconnect.is_resume_handle_rejection(
            error, resumed_with_handle=True, handle_refreshed=True
        ))
        self.assertTrue(reconnect.is_invalid_live_request(error))
        self.assertFalse(reconnect.is_invalid_api_key(error))

    def test_only_actual_key_errors_trigger_key_reconfiguration(self):
        self.assertTrue(reconnect.is_invalid_api_key(
            Exception("1007 API key not valid")
        ))
        self.assertFalse(reconnect.is_invalid_api_key(
            Exception("1007 None. Request contains an invalid argument.")
        ))

    def test_unresumed_transient_drop_does_not_discard_new_handle(self):
        self.assertFalse(reconnect.is_resume_handle_rejection(
            Exception("1011 Internal error occurred"),
            resumed_with_handle=False,
            handle_refreshed=True,
        ))

    def test_grouped_exception_is_unwrapped(self):
        try:
            raise ExceptionGroup("g", [Exception("1011 Internal error occurred")])
        except BaseException as grouped:
            self.assertTrue(reconnect.is_transient_disconnect(grouped))
            self.assertTrue(reconnect.is_resume_handle_rejection(
                grouped, resumed_with_handle=True, handle_refreshed=False
            ))

    def test_reconnect_signal_keep_context(self):
        try:
            raise ExceptionGroup("g", [reconnect.ReconnectSignal(keep_context=False)])
        except BaseException as grouped:
            self.assertTrue(reconnect.is_reconnect_signal(grouped))
            self.assertFalse(reconnect.keep_context_of(grouped))


class RealtimeAudioTests(unittest.TestCase):
    def test_microphone_pcm_is_sent_as_sample_rate_aware_audio(self):
        class StopLoop(Exception):
            pass

        class Session:
            def __init__(self):
                self.calls = []

            async def send_realtime_input(self, **kwargs):
                self.calls.append(kwargs)
                raise StopLoop

        class Queue:
            async def get(self):
                return {
                    "data": b"\x00\x00",
                    "mime_type": f"audio/pcm;rate={audio_pipeline.SEND_SAMPLE_RATE}",
                }

        session = Session()
        host = type("Host", (), {"out_queue": Queue(), "session": session})()
        with self.assertRaises(StopLoop):
            asyncio.run(audio_pipeline.send_realtime(host))

        self.assertEqual(
            session.calls,
            [{
                "audio": {
                    "data": b"\x00\x00",
                    "mime_type": f"audio/pcm;rate={audio_pipeline.SEND_SAMPLE_RATE}",
                }
            }],
        )


class LiveConnectTimeoutTests(unittest.TestCase):
    def test_live_connection_closes_after_success(self):
        from main import _live_connection

        class Context:
            exited = False

            async def __aenter__(self):
                return "session"

            async def __aexit__(self, *_args):
                self.exited = True

        context = Context()
        client = type("Client", (), {"aio": type("Aio", (), {
            "live": type("Live", (), {"connect": lambda *_a, **_k: context})()
        })()})()

        async def use_session():
            async with _live_connection(client, model="test", config={}) as session:
                self.assertEqual(session, "session")

        asyncio.run(use_session())
        self.assertTrue(context.exited)

    def test_live_connection_handshake_times_out(self):
        from main import _live_connection

        class Context:
            async def __aenter__(self):
                await asyncio.sleep(0.1)

            async def __aexit__(self, *_args):
                return False

        context = Context()
        client = type("Client", (), {"aio": type("Aio", (), {
            "live": type("Live", (), {"connect": lambda *_a, **_k: context})()
        })()})()

        async def use_session():
            async with _live_connection(client, model="test", config={}):
                self.fail("a timed-out handshake must not open a session")

        with patch("main.LIVE_CONNECT_TIMEOUT", 0.01):
            with self.assertRaises(TimeoutError):
                asyncio.run(use_session())


class OfflineSpeechTests(unittest.TestCase):
    def test_offline_command_gets_a_spoken_acknowledgement_when_no_model_is_up(self):
        from main import JarvisLive

        host = object.__new__(JarvisLive)
        host._loop = None
        host.session = None
        host._pending_text = None
        host._pending_text_at = 0.0
        host.ui = Mock()

        with patch("main.command_router", Mock(route=Mock(return_value=None))), \
                patch.object(host, "_try_local_fallback", return_value=False), \
                patch.object(host, "_speak_local") as speak:
            host._on_text_command("What time is it?")

        self.assertEqual(host._pending_text, "What time is it?")
        self.assertTrue(host._pending_text_at > 0)
        speak.assert_called_once()
        self.assertIn("can't reach an AI model", speak.call_args.args[0])

    def test_reply_uses_local_speech_when_live_session_is_down(self):
        import threading

        from main import JarvisLive

        host = object.__new__(JarvisLive)
        host._loop = None
        host.session = None
        host.ui = Mock()
        host._offline_tts_lock = threading.Lock()
        host._speaking_lock = threading.Lock()
        host._is_speaking = False
        engine = Mock()
        tts = Mock(init=Mock(return_value=engine))

        with patch("main.threading.Thread") as worker, \
                patch.dict(sys.modules, {"pyttsx3": tts}):
            host.speak("The offline model answered.")
            worker.assert_called_once()
            worker.call_args.kwargs["target"]()

        engine.say.assert_called_once_with("The offline model answered.")
        engine.runAndWait.assert_called_once_with()
        engine.stop.assert_called_once_with()

    def test_local_speech_falls_back_to_web_speech_when_sapi_fails(self):
        import threading

        from main import JarvisLive

        host = object.__new__(JarvisLive)
        host.ui = Mock()
        host._offline_tts_lock = threading.Lock()
        host._speaking_lock = threading.Lock()
        host._is_speaking = False
        tts = Mock(init=Mock(side_effect=OSError("SAPI unavailable")))

        with patch("main.threading.Thread") as worker, \
                patch.dict(sys.modules, {"pyttsx3": tts}):
            host._speak_local("Neo can speak.")
            worker.call_args.kwargs["target"]()

        host.ui.speak_local.assert_called_once_with("Neo can speak.")


if __name__ == "__main__":
    unittest.main()
