import base64
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from actions import image_creator


class ImageCreatorTests(unittest.TestCase):
    def test_text_prompt_creates_file_and_hud_preview(self):
        with tempfile.TemporaryDirectory() as directory:
            client = SimpleNamespace(
                interactions=SimpleNamespace(
                    create=mock.Mock(return_value=SimpleNamespace(
                        output_image=SimpleNamespace(
                            data=base64.b64encode(b"\x89PNG\r\n\x1a\nimage").decode("ascii")
                        )
                    ))
                ),
                close=mock.Mock(),
            )
            player = SimpleNamespace(eval_js=mock.Mock())
            with (
                mock.patch.object(image_creator, "OUTPUT_DIR", Path(directory)),
                mock.patch.object(image_creator, "get_gemini_key", return_value="test-key"),
                mock.patch.object(image_creator, "_client", return_value=client),
            ):
                result = image_creator.create_image(
                    {"prompt": "A red fox under the northern lights"}, player
                )

            client.interactions.create.assert_called_once()
            self.assertEqual(
                client.interactions.create.call_args.kwargs["timeout"],
                image_creator.GENERATION_TIMEOUT_SECONDS,
            )
            client.close.assert_called_once_with()
            self.assertIn("generated from text", result)
            output = next(Path(directory).glob("*.png"))
            self.assertEqual(output.read_bytes(), b"\x89PNG\r\n\x1a\nimage")
            player.eval_js.assert_called_once()
            self.assertIn("pyShowGeneratedImage", player.eval_js.call_args.args[0])

    def test_reference_photo_is_sent_as_image_and_prompt(self):
        with tempfile.TemporaryDirectory() as directory:
            reference = Path(directory) / "reference.png"
            reference.write_bytes(b"\x89PNG\r\n\x1a\nreference")
            response = SimpleNamespace(
                output_image=SimpleNamespace(
                    data=base64.b64encode(b"\x89PNG\r\n\x1a\ngenerated").decode("ascii")
                )
            )
            client = SimpleNamespace(
                interactions=SimpleNamespace(create=mock.Mock(return_value=response)),
                close=mock.Mock(),
            )
            with (
                mock.patch.object(image_creator, "OUTPUT_DIR", Path(directory) / "out"),
                mock.patch.object(image_creator, "get_gemini_key", return_value="test-key"),
                mock.patch.object(image_creator, "_client", return_value=client),
            ):
                result = image_creator.create_image({
                    "prompt": "Turn this into a watercolor illustration",
                    "reference_image": str(reference),
                })

            call = client.interactions.create.call_args.kwargs
            client.close.assert_called_once_with()
            self.assertEqual(call["model"], image_creator.MODEL)
            self.assertEqual(call["input"][0]["text"], "Turn this into a watercolor illustration")
            self.assertEqual(call["input"][1]["mime_type"], "image/png")
            self.assertEqual(
                base64.b64decode(call["input"][1]["data"]),
                reference.read_bytes(),
            )
            self.assertIn("edited from reference photo", result)

    def test_invalid_reference_and_empty_prompt_fail_before_network(self):
        with tempfile.TemporaryDirectory() as directory:
            unsupported = Path(directory) / "reference.bmp"
            unsupported.write_bytes(b"not supported")
            with self.assertRaisesRegex(ValueError, "Describe the image"):
                image_creator.create_image({"prompt": " "})
            with self.assertRaisesRegex(ValueError, "JPEG, PNG, or WebP"):
                image_creator.create_image({
                    "prompt": "Make an image",
                    "reference_image": str(unsupported),
                })


if __name__ == "__main__":
    unittest.main()
