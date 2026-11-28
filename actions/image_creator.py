"""Generate or edit images with Gemini's native image-generation models."""
from __future__ import annotations

import base64
import binascii
import json
import mimetypes
import os
import uuid
from datetime import datetime
from pathlib import Path

from memory.config_manager import get_gemini_key

MODEL = "gemini-nano-banana-2.1"
MAX_PROMPT_CHARS = 4000
MAX_REFERENCE_BYTES = 20 * 1024 * 1024
GENERATION_TIMEOUT_SECONDS = 180
ALLOWED_REFERENCE_TYPES = {"image/jpeg", "image/png", "image/webp"}
OUTPUT_DIR = Path.home() / "Pictures" / "JARVIS Generated"


def _client(api_key: str):
    from google import genai
    return genai.Client(api_key=api_key)


def _load_reference(raw_path: str | None) -> dict | None:
    if not raw_path:
        return None
    path = Path(raw_path).expanduser().resolve(strict=True)
    if not path.is_file():
        raise ValueError("The reference image path is not a file.")
    mime_type = mimetypes.guess_type(path.name)[0]
    if mime_type not in ALLOWED_REFERENCE_TYPES:
        raise ValueError("Reference photo must be JPEG, PNG, or WebP.")
    size = path.stat().st_size
    if size > MAX_REFERENCE_BYTES:
        raise ValueError("Reference image is larger than the 20 MB limit.")
    data = base64.b64encode(path.read_bytes()).decode("ascii")
    return {"type": "image", "data": data, "mime_type": mime_type}


def create_image(parameters: dict, player=None) -> str:
    """Generate from a text prompt, optionally editing from a local reference."""
    prompt = str(parameters.get("prompt") or "").strip()
    if not prompt:
        raise ValueError("Describe the image you want me to create.")
    if len(prompt) > MAX_PROMPT_CHARS:
        raise ValueError(f"Image prompt must be {MAX_PROMPT_CHARS} characters or fewer.")

    reference = str(parameters.get("reference_image") or "").strip() or None
    contents = [{"type": "text", "text": prompt}]
    if reference:
        image_part = _load_reference(reference)
        if image_part:
            contents.append(image_part)

    api_key = get_gemini_key()
    if not api_key:
        raise RuntimeError("Gemini API key is not configured.")

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    client = _client(api_key)
    try:
        response = client.interactions.create(
            model=MODEL,
            input=contents if reference else prompt,
            timeout=GENERATION_TIMEOUT_SECONDS,
        )
    finally:
        client.close()
    image = getattr(response, "output_image", None)
    image_data = getattr(image, "data", None)
    if not image_data:
        raise RuntimeError("Gemini returned no generated image.")
    try:
        image_bytes = base64.b64decode(image_data, validate=True)
    except (ValueError, binascii.Error):
        raise RuntimeError("Gemini returned invalid image data.") from None
    if not image_bytes:
        raise RuntimeError("Gemini returned an empty image.")

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    output_path = OUTPUT_DIR / f"jarvis_image_{timestamp}_{uuid.uuid4().hex[:8]}.png"
    temp_path = output_path.with_name(f".{output_path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temp_path.open("xb") as output:
            output.write(image_bytes)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temp_path, output_path)
    finally:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass

    if player:
        player.eval_js(
            "window.pyShowGeneratedImage("
            f"{json.dumps(output_path.as_uri())}, "
            f"{json.dumps(prompt[:300])});"
        )
    mode = "edited from reference photo" if reference else "generated from text"
    return f"Image {mode} and saved to: {output_path}"
