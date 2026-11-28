from __future__ import annotations

import tempfile
import unittest
import shutil
import subprocess
from pathlib import Path
from unittest import mock

try:
    from PIL import Image
except ImportError:  # pragma: no cover - optional in a developer-only test environment
    Image = None

from launcher import file_ops, services


class LauncherFileTests(unittest.TestCase):
    def test_unique_outputs_never_overwrite(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "photo.png"
            first = file_ops.unique_output(source, "converted", "webp")
            first.touch()
            second = file_ops.unique_output(source, "converted", "webp")
            self.assertNotEqual(first, second)
            self.assertEqual(second.name, "photo_converted_2.webp")

    @unittest.skipIf(Image is None, "Pillow is optional")
    def test_batch_image_conversion_preserves_sources_and_outputs_unique_files(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "photo.png"
            Image.new("RGBA", (8, 6), (20, 30, 40, 255)).save(source)
            original = source.read_bytes()
            result = file_ops.convert_files([str(source)], "webp")
            output = Path(result[0])
            self.assertTrue(output.is_file())
            self.assertEqual(output.suffix, ".webp")
            self.assertEqual(source.read_bytes(), original)
            second = file_ops.convert_files([str(source)], "webp")
            self.assertNotEqual(result[0], second[0])

    @unittest.skipIf(Image is None, "Pillow is optional")
    def test_image_resize_creates_sibling_without_touching_original(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "photo.png"
            Image.new("RGB", (10, 5), "cyan").save(source)
            output = Path(file_ops.image_tool(str(source), "resize", width=20))
            with Image.open(output) as result:
                self.assertEqual(result.size, (20, 10))
            with Image.open(source) as original:
                self.assertEqual(original.size, (10, 5))

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg is optional")
    def test_ffmpeg_conversion_creates_sibling_and_preserves_source(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "sample.mp4"
            subprocess.run([shutil.which("ffmpeg"), "-nostdin", "-hide_banner",
                "-loglevel", "error", "-f", "lavfi", "-i",
                "color=c=black:s=32x32:d=0.2", "-pix_fmt", "yuv420p", "-y",
                str(source)], check=True, timeout=30)
            original = source.read_bytes()
            outputs = file_ops.convert_files([str(source)], "webm")
            self.assertTrue(Path(outputs[0]).is_file())
            self.assertEqual(source.read_bytes(), original)


class ShortcutResolutionTests(unittest.TestCase):
    def tearDown(self):
        with services._CACHE_LOCK:
            services._CACHE.clear()

    def test_ambiguous_application_name_falls_through(self):
        with services._CACHE_LOCK:
            services._CACHE[:] = [
                {"name": "Chrome Stable", "path": "x.lnk", "kind": "shortcut"},
                {"name": "Chrome Beta", "path": "y.lnk", "kind": "shortcut"},
            ]
        self.assertIsNone(services.open_app_command("open Chrome"))

    def test_unmatched_command_falls_through_without_guessing_a_path(self):
        with services._CACHE_LOCK:
            services._CACHE.clear()
        self.assertIsNone(services.open_app_command("open some made up app"))

    def test_simple_app_command_uses_the_discovered_shortcut(self):
        with services._CACHE_LOCK:
            services._CACHE[:] = [
                {"name": "Visual Studio Code", "path": "code.lnk", "kind": "shortcut"}
            ]
        with mock.patch.object(services, "launch_shortcut", return_value="code") as launch:
            self.assertEqual(services.open_app_command("open Visual Studio Code"),
                             "Opened code.")
        launch.assert_called_once_with("code.lnk")

    def test_projects_folder_command_uses_existing_verified_path(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "Projects").mkdir()
            with mock.patch.object(services.sys, "platform", "win32"), \
                    mock.patch.object(services.os, "startfile", create=True) as open_path:
                result = services.open_folder_command("open my projects folder", home=root)
            self.assertEqual(result, "Opened projects folder.")
            open_path.assert_called_once()
            self.assertEqual(Path(open_path.call_args.args[0]).resolve(),
                             (root / "Projects").resolve())

    def test_voice_conversion_request_dispatches_without_ai(self):
        calls = []
        services.set_command_handler(calls.append)
        try:
            answer = services.route_launcher_command("convert these images to WebP")
        finally:
            services.set_command_handler(None)
        self.assertEqual(answer, "Choose the files to convert to WEBP.")
        self.assertEqual(calls, ["convert:webp"])


class WhatsAppRemovalTests(unittest.TestCase):
    def test_removed_platform_cannot_fall_through_to_desktop_typing(self):
        from actions import send_message
        with mock.patch.object(send_message, "_desktop_send") as desktop_send:
            result = send_message._resolve_platform("WhatsApp")("someone", "hello")
        self.assertIn("removed", result)
        desktop_send.assert_not_called()


if __name__ == "__main__":
    unittest.main()
