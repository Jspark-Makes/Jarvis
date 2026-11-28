"""Submit short composed-video renders to JSON2Video."""
from __future__ import annotations

import os
from pathlib import Path

import requests

API_URL = "https://api.json2video.com/v2/movies"
PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BACKGROUND_IMAGE = "https://cdn.json2video.com/assets/images/london-01.jpg"
MAX_PROMPT_CHARS = 4000
REQUEST_TIMEOUT_SECONDS = 30
ALLOWED_RESOLUTIONS = {"full-hd", "hd", "sd"}


def _api_key() -> str:
    from dotenv import load_dotenv

    load_dotenv(dotenv_path=PROJECT_ROOT / ".env", override=False)
    api_key = os.environ.get("JSON2VIDEO_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError(
            "JSON2VIDEO_API_KEY is not configured. Set it in the project .env file."
        )
    if len(api_key) > 512 or any(ord(char) < 33 or ord(char) > 126 for char in api_key):
        raise ValueError("JSON2VIDEO_API_KEY contains invalid characters.")
    return api_key


def create_video(parameters: dict) -> str:
    """Submit a five-second image-and-text composition and return its project ID."""
    prompt = str(parameters.get("prompt") or "").strip()
    if not prompt:
        raise ValueError("Describe the text or scene you want in the video.")
    if len(prompt) > MAX_PROMPT_CHARS:
        raise ValueError(f"Video prompt must be {MAX_PROMPT_CHARS} characters or fewer.")

    resolution = str(parameters.get("resolution") or "full-hd").strip().lower()
    if resolution not in ALLOWED_RESOLUTIONS:
        raise ValueError(
            f"Resolution must be one of: {', '.join(sorted(ALLOWED_RESOLUTIONS))}."
        )

    api_key = _api_key()

    payload = {
        "resolution": resolution,
        "scenes": [{
            "duration": 5,
            "elements": [
                {"type": "image", "src": DEFAULT_BACKGROUND_IMAGE},
                {"type": "text", "text": prompt, "style": "001"},
            ],
        }],
    }

    try:
        with requests.Session() as session:
            session.trust_env = False
            response = session.post(
                API_URL,
                json=payload,
                headers={
                    "x-api-key": api_key,
                    "Content-Type": "application/json",
                },
                timeout=REQUEST_TIMEOUT_SECONDS,
                allow_redirects=False,
            )
    except requests.exceptions.ConnectionError:
        raise RuntimeError("Could not connect to the JSON2Video API.") from None
    except requests.exceptions.Timeout:
        raise RuntimeError("The JSON2Video request timed out.") from None
    except requests.exceptions.RequestException:
        raise RuntimeError("The request to JSON2Video failed.") from None

    if response.status_code not in (200, 201, 202):
        if response.status_code in (401, 403):
            raise RuntimeError(
                "JSON2Video rejected the API key. Check JSON2VIDEO_API_KEY in .env."
            )
        raise RuntimeError(
            f"JSON2Video rejected the video request (HTTP {response.status_code})."
        )

    try:
        data = response.json()
    except ValueError:
        raise RuntimeError("JSON2Video returned an invalid JSON response.") from None
    project_id = data.get("project") if isinstance(data, dict) else None
    if (
        not isinstance(project_id, str)
        or not project_id.strip()
        or len(project_id) > 256
        or any(ord(char) < 33 or ord(char) > 126 for char in project_id)
    ):
        raise RuntimeError("JSON2Video response did not contain a valid project ID.")

    return (
        f"JSON2Video accepted the render request. Project ID: {project_id.strip()}. "
        "Rendering is asynchronous; this response does not mean the video is finished."
    )
