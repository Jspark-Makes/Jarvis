"""Regression tests for the electronics identification feature.

These assert the safety contract, not the vision model: identification must be
advisory, confidence-gated, and must never fabricate a pinout. No camera and no
API key are needed — the network call is monkeypatched out.
"""
from __future__ import annotations

import unittest
from unittest import mock

import actions.identify_component as ic


class JsonExtractionTests(unittest.TestCase):
    def test_parses_plain_json(self) -> None:
        out = ic._extract_json('{"identified": true, "name": "1N4007", "confidence": 0.93}')
        self.assertIsNotNone(out)
        self.assertEqual(out["name"], "1N4007")

    def test_parses_fenced_json(self) -> None:
        raw = '```json\n{"identified": true, "name": "LED", "confidence": 0.9}\n```'
        self.assertEqual(ic._extract_json(raw)["name"], "LED")

    def test_parses_json_embedded_in_prose(self) -> None:
        raw = 'Sure! Here it is: {"identified": false, "confidence": 0.2} hope that helps'
        self.assertFalse(ic._extract_json(raw)["identified"])

    def test_garbage_returns_none(self) -> None:
        self.assertIsNone(ic._extract_json("I cannot tell what this is."))
        self.assertIsNone(ic._extract_json(""))


class DatasheetTests(unittest.TestCase):
    def test_known_part_returns_verified_entry(self) -> None:
        ds = ic._load_datasheet("ESP32-WROOM-32")
        self.assertIsNotNone(ds)
        self.assertIn("3V3", ds["pins"])

    def test_slug_normalizes_punctuation(self) -> None:
        self.assertIsNotNone(ic._load_datasheet("esp32 wroom 32"))

    def test_unknown_part_returns_none(self) -> None:
        # The correct, safe answer: no verified data -> no data.
        self.assertIsNone(ic._load_datasheet("Totally Made Up Part 9000"))


class CameraPathRegressionTests(unittest.TestCase):
    """Guards the NameError bug in actions/screen_processor._probe.

    _probe caches a boolean but must ALSO bind the imported module into the
    module globals, because screen_processor's own functions reference cv2 as
    a bare name. A module-level __getattr__ does not satisfy those lookups, so
    without the binding _cv2_backend/_capture_camera raised NameError and every
    camera request returned 'unable to access camera'.
    """

    def test_probe_binds_module_name_into_globals(self) -> None:
        import actions.screen_processor as sp
        if not sp._probe("cv2"):
            self.skipTest("opencv-python not installed")
        # The bare name must now resolve inside the module.
        self.assertIn("cv2", vars(sp), "_probe must bind globals()['cv2']")
        self.assertTrue(hasattr(vars(sp)["cv2"], "VideoCapture"))

    def test_cv2_backend_resolves_without_nameerror(self) -> None:
        import actions.screen_processor as sp
        if not sp._probe("cv2"):
            self.skipTest("opencv-python not installed")
        # Previously raised NameError: name 'cv2' is not defined.
        self.assertIsInstance(sp._cv2_backend(), int)

class SafetyContractTests(unittest.TestCase):
    def test_low_confidence_refuses_to_name_the_part(self) -> None:
        frame = (b"fake-jpeg", "image/jpeg")
        model_reply = '{"identified": true, "name": "Ne555", "category": "ic", "confidence": 0.4}'
        with mock.patch.object(ic, "_capture_camera", return_value=frame), \
             mock.patch.object(ic, "_run_vision", return_value=model_reply):
            out = ic.identify_component({})
        self.assertIn("not assert", out.replace("will not assert", "not assert"))
        # The refusal path must not leak a pinout or voltage.
        self.assertNotIn("GPIO", out)
        self.assertNotIn("3.3V", out)

    def test_unidentified_returns_rejection(self) -> None:
        frame = (b"fake-jpeg", "image/jpeg")
        with mock.patch.object(ic, "_capture_camera", return_value=frame), \
             mock.patch.object(ic, "_run_vision", return_value='{"identified": false}'):
            out = ic.identify_component({})
        self.assertEqual(out, ic._REJECTION)

    def test_high_confidence_without_datasheet_makes_no_pin_claims(self) -> None:
        frame = (b"fake-jpeg", "image/jpeg")
        reply = '{"identified": true, "name": "Weird Relay Z", "category": "other", "confidence": 0.95}'
        with mock.patch.object(ic, "_capture_camera", return_value=frame), \
             mock.patch.object(ic, "_run_vision", return_value=reply), \
             mock.patch.object(ic, "_store_inventory"):
            out = ic.identify_component({})
        self.assertIn("Weird Relay Z", out)
        self.assertIn("do not have a verified datasheet", out)
        self.assertNotIn("pin", out.lower().replace("pinout", ""))  # no invented pins

    def test_camera_failure_is_handled_gracefully(self) -> None:
        with mock.patch.object(ic, "_capture_camera", side_effect=RuntimeError("no cam")):
            out = ic.identify_component({})
        self.assertIn("could not access the camera", out.lower())


class _FakePlayer:
    """Records HUD calls so tests can assert the return-to-chat behavior."""""

    def __init__(self) -> None:
        self.camera_stopped = 0
        self.frames_shown = 0
    def write_log(self, _text: str) -> None:
        pass
    def show_camera_frame(self, _bytes: bytes) -> None:
        self.frames_shown += 1
    def stop_camera_stream(self) -> None:
        self.camera_stopped += 1
class ReturnToChatTests(unittest.TestCase):
    # After any look-at-component the HUD must go back to its normal chat state
    # (camera stream closed) - no lingering vision mode, on every exit path.

    def test_hud_reset_after_successful_identification(self) -> None:
        player = _FakePlayer()
        reply = '{"identified": true, "name": "ESP32-WROOM-32", "category": "module", "confidence": 0.97}'
        with mock.patch.object(ic, "_capture_camera", return_value=(b"jpeg", "image/jpeg")), \
             mock.patch.object(ic, "_run_vision", return_value=reply), \
             mock.patch.object(ic, "_store_inventory"):
            out = ic.identify_component({"question": "what is this?"}, player=player)
        self.assertIn("ESP32", out)
        self.assertEqual(player.camera_stopped, 1)

    def test_hud_reset_after_refusal(self) -> None:
        player = _FakePlayer()
        with mock.patch.object(ic, "_capture_camera", return_value=(b"jpeg", "image/jpeg")), \
             mock.patch.object(ic, "_run_vision", return_value='{"identified": false}'):
            out = ic.identify_component({}, player=player)
        self.assertEqual(out, ic._REJECTION)
        self.assertEqual(player.camera_stopped, 1)

    def test_hud_reset_even_if_camera_fails(self) -> None:
        player = _FakePlayer()
        with mock.patch.object(ic, "_capture_camera", side_effect=RuntimeError("no cam")):
            out = ic.identify_component({}, player=player)
        self.assertIn("could not access the camera", out.lower())
        self.assertEqual(player.camera_stopped, 1)

    def test_hud_reset_even_if_vision_call_raises(self) -> None:
        player = _FakePlayer()
        with mock.patch.object(ic, "_capture_camera", return_value=(b"jpeg", "image/jpeg")), \
             mock.patch.object(ic, "_run_vision", side_effect=RuntimeError("boom")):
            out =     out = ic.identify_component({}, player=player)
            # The unexpected error must NOT escape into the voice pipeline, and the
            # UI must still return to normal chat.
            self.assertIsInstance(out, str)
            self.assertIn("back to normal", out.lower())
            self.assertEqual(player.camera_stopped, 1)

    def test_missing_stop_method_is_safe(self) -> None:
        class _Bare:
            pass
        # Must not raise when the player has no stop_camera_stream.
        with mock.patch.object(ic, "_capture_camera", return_value=(b"jpeg", "image/jpeg")), \
             mock.patch.object(ic, "_run_vision", return_value='{"identified": false}'):
            out = ic.identify_component({}, player=_Bare())
        self.assertEqual(out, ic._REJECTION)

if __name__ == "__main__":
    unittest.main()
