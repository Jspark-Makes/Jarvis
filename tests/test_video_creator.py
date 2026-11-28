from __future__ import annotations

import os
import unittest
from unittest import mock

from actions import video_creator
from core import permissions


class VideoCreatorTests(unittest.TestCase):
    def _session(self, response):
        session = mock.MagicMock()
        session.__enter__.return_value = session
        session.post.return_value = response
        return session

    def test_submits_json2video_composition_and_returns_project_id(self):
        response = mock.Mock(status_code=200)
        response.json.return_value = {"project": "project-123"}
        session = self._session(response)

        with (
            mock.patch.dict(os.environ, {"JSON2VIDEO_API_KEY": "test-api-key"}),
            mock.patch("dotenv.load_dotenv"),
            mock.patch.object(video_creator.requests, "Session", return_value=session),
        ):
            result = video_creator.create_video({"prompt": "Hello from my terminal"})

        self.assertIn("Project ID: project-123", result)
        self.assertIn("Rendering is asynchronous", result)
        self.assertFalse(session.trust_env)
        session.post.assert_called_once_with(
            video_creator.API_URL,
            json={
                "resolution": "full-hd",
                "scenes": [{
                    "duration": 5,
                    "elements": [
                        {
                            "type": "image",
                            "src": video_creator.DEFAULT_BACKGROUND_IMAGE,
                        },
                        {
                            "type": "text",
                            "text": "Hello from my terminal",
                            "style": "001",
                        },
                    ],
                }],
            },
            headers={
                "x-api-key": "test-api-key",
                "Content-Type": "application/json",
            },
            timeout=video_creator.REQUEST_TIMEOUT_SECONDS,
            allow_redirects=False,
        )

    def test_requires_configuration_and_valid_request_before_network(self):
        with (
            mock.patch.dict(os.environ, {}, clear=True),
            mock.patch("dotenv.load_dotenv"),
            mock.patch.object(video_creator.requests, "Session") as session,
        ):
            with self.assertRaisesRegex(RuntimeError, "JSON2VIDEO_API_KEY"):
                video_creator.create_video({"prompt": "Hello"})
            with self.assertRaisesRegex(ValueError, "Describe the text or scene"):
                video_creator.create_video({"prompt": " "})
            with self.assertRaisesRegex(ValueError, "Resolution must be one of"):
                video_creator.create_video({"prompt": "Hello", "resolution": "4k"})
            session.assert_not_called()

    def test_authentication_failure_does_not_echo_server_body(self):
        response = mock.Mock(status_code=401)
        response.text = "sensitive server response"
        session = self._session(response)

        with (
            mock.patch.dict(os.environ, {"JSON2VIDEO_API_KEY": "test-api-key"}),
            mock.patch("dotenv.load_dotenv"),
            mock.patch.object(video_creator.requests, "Session", return_value=session),
        ):
            with self.assertRaisesRegex(RuntimeError, "JSON2Video rejected the API key") as error:
                video_creator.create_video({"prompt": "Hello"})

        self.assertNotIn(response.text, str(error.exception))

    def test_video_generation_is_always_confirmation_gated(self):
        self.assertEqual(permissions.profile_for("video_creator"), "confirm")


if __name__ == "__main__":
    unittest.main()
