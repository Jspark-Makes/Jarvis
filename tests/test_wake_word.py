import unittest
from unittest.mock import patch

from core import wake_word


class WakeWordTests(unittest.TestCase):
    def tearDown(self):
        wake_word.configure(False)

    def test_unavailable_recognizer_never_opens_on_loud_audio(self):
        wake_word.configure(True, "neo")
        with patch.object(wake_word, "_get_recognizer", return_value=None):
            self.assertFalse(wake_word.detect(b"\xff\x7f" * 16000))
            self.assertFalse(wake_word.is_open())
            self.assertEqual(wake_word.backend_name(), "unavailable")

    def test_only_recognized_neo_phrase_opens_gate(self):
        class Recognizer:
            def AcceptWaveform(self, _audio):
                return True

            def Result(self):
                return '{"text":"neo please"}'

        wake_word.configure(True, "neo")
        with patch.object(wake_word, "_get_recognizer", return_value=("vosk", Recognizer())):
            self.assertTrue(wake_word.detect(b"\0\0" * 16000))
            self.assertTrue(wake_word.is_open())

    def test_word_containing_neo_is_not_a_wake_phrase(self):
        class Recognizer:
            def AcceptWaveform(self, _audio):
                return True

            def Result(self):
                return '{"text":"neon lights"}'

        wake_word.configure(True, "neo")
        with patch.object(wake_word, "_get_recognizer", return_value=("vosk", Recognizer())):
            self.assertFalse(wake_word.detect(b"\0\0" * 16000))
            self.assertFalse(wake_word.is_open())


if __name__ == "__main__":
    unittest.main()
