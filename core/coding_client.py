"""Shared coding-model client for JARVIS.

The coding features (code_helper, dev_agent) run on OpenRouter with the free
`nvidia/nemotron-3-ultra-550b-a55b:free` model. Everything else in JARVIS --
live voice, vision, file/screen processing, web search -- still uses Gemini,
which is why the Gemini key is left untouched in config.

OpenRouter speaks the OpenAI wire format, but the 'openai' SDK is NOT used here:
it was the only importer of that package, it was never in requirements.txt, and a
direct POST over 'requests' needs no dependency JARVIS does not already have.

Keeping the client in one place means the coding features share a single key,
base URL and model name instead of each file hard-coding its own.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path


def get_base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


BASE_DIR        = get_base_dir()
API_CONFIG_PATH = BASE_DIR / "config" / "api_keys.json"

# OpenRouter -- OpenAI-compatible chat-completions endpoint.
DEFAULT_BASE_URL = "https://openrouter.ai/api/v1"
# The `:free` variant is the no-cost tier of the same model.
DEFAULT_MODEL    = "nvidia/nemotron-3-ultra-550b-a55b:free"

# OpenRouter asks callers to identify themselves; these are informational
# headers and are safe to leave as-is.
APP_REFER = "https://github.com/"
APP_TITLE   = "JARVIS"


def load_config() -> dict:
    """Read config/api_keys.json, tolerating a missing or malformed file."""
    try:
        with open(API_CONFIG_PATH, "r", encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


def get_api_key() -> str:
    """The OpenRouter key. Falls back to the OPENROUTER_API_KEY
    environment variable so it can be supplied without editing the config."""
    # `.env` / environment / legacy config, one rule for every secret.
    from core.secrets import get as _secret
    key = _secret("openrouter_api_key")
    if not key:
        raise RuntimeError("OPENROUTER_API_KEY is not set. Add it to the project .env file.")
    return key


def get_base_url() -> str:
    return (load_config().get("openrouter_base_url") or DEFAULT_BASE_URL).rstrip("/")


def get_model() -> str:
    return (load_config().get("coding_model") or DEFAULT_MODEL).strip()


class CodingClient:
    """Minimal chat client shaped like the Gemini wrapper the callers used.

    `generate_content(contents)` mirrors the previous interface so the coding
    call sites read the same as before, while the text is pulled from a single
    string prompt or a list of {role, parts} turns.
    """

    def __init__(self, model: str | None = None):
        self.model = model or get_model()
        self.base_url = get_base_url()
        self.api_key = get_api_key()

    def _post(self, messages: list[dict], timeout: int = 120) -> dict:
        """One chat-completions call to OpenRouter, over plain HTTP.

        OpenRouter speaks the OpenAI wire format, so an OpenAI SDK used to be the
        transport here -- but it was the ONLY thing importing 'openai', it was not
        in requirements.txt, and it failed on a fresh install. A direct POST to the
        same endpoint removes the dependency and needs nothing that is not already
        required: 'requests' is used throughout JARVIS.
        """
        import requests

        resp = requests.post(
            f"{self.base_url}/chat/completions",
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
                # OpenRouter's optional attribution headers.
                "HTTP-Referer": APP_REFER,
                "X-Title": APP_TITLE,
            },
            json={"model": self.model, "messages": messages},
            timeout=timeout,
        )
        if resp.status_code != 200:
            # Surface OpenRouter's own message rather than a bare status code: it
            # says which of key / model / rate-limit went wrong.
            detail = ""
            try:
                detail = (resp.json().get("error") or {}).get("message") or ""
            except Exception:
                detail = (resp.text or "")[:200]
            raise RuntimeError(
                f"OpenRouter request failed ({resp.status_code}): {detail or 'no detail'}"
            )
        return resp.json()

    @staticmethod
    def _to_messages(contents) -> list[dict]:
        """Normalise a plain prompt string or Gemini-style turns into OpenAI
        chat messages."""
        if isinstance(contents, str):
            return [{"role": "user", "content": contents}]
        if isinstance(contents, dict):
            contents = [contents]

        messages: list[dict] = []
        for item in contents or []:
            if isinstance(item, str):
                messages.append({"role": "user", "content": item})
                continue
            role = item.get("role", "user")
            role = "assistant" if role == "model" else role   # Gemini names it "model"
            parts = item.get("parts") or item.get("content") or ""
            if isinstance(parts, list):
                text = "".join(
                    p if isinstance(p, str) else (p.get("text") or "")
                    for p in parts
                )
            else:
                text = str(parts)
            messages.append({"role": role, "content": text})

        return messages or [{"role": "user", "content": ""}]

    def generate_content(self, contents):
        payload = self._post(self._to_messages(contents))
        choices = payload.get("choices") or []
        text = (choices[0].get("message", {}).get("content") or "") if choices else ""

        # Match the tiny slice of the Gemini response object the callers use.
        class _Response:
            def __init__(self, text: str):
                self.text = text

        return _Response(text)


def get_client(model: str | None = None) -> CodingClient:
    """Convenience factory used by the coding actions."""
    return CodingClient(model)
