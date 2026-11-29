"""One place that asks a language model, for features that must not depend on one.

WHY THIS EXISTS

    Computer Use needs three model calls per run (plan, critique, summarise). It
    was using core.coding_client, which talks to OpenRouter — and the OpenRouter
    key in this installation is rejected (401 "User not found"), which also
    affects dev_agent and code_helper. The Gemini key in the same config file
    works. Rather than swap the endpoint inside coding_client and break the
    coding tools' model choice, this module asks GEMINI, and falls back to the
    coding client only if Gemini is unavailable.

MODEL CHAIN, NOT ONE MODEL

    Measured: `gemini-flash-latest` returned 503 UNAVAILABLE (high demand) while
    `gemini-2.5-flash` answered in 0.8s on the same key. A single model name is a
    single point of failure for a feature that runs unattended, so the chain is
    tried in order and the first success wins. The winner is remembered for the
    process, so the second and third calls of a run do not re-pay for a failing
    model.

WHAT IT NEVER DOES

    It never invents a reply. Every failure path returns None, and every caller
    has a deterministic fallback — the Computer Use planner has one by design, so
    a model outage degrades the feature instead of breaking it.
"""

from __future__ import annotations

import json
import threading
import time
from typing import Optional

_API_CONFIG = "config/api_keys.json"

# Pause before the second pass over the model chain.
BACKOFF_SECONDS = 1.2

# Ordered by observed reliability + speed on this installation:
# `gemini-flash-latest` returned 503 UNAVAILABLE while gemini-2.5-flash answered
# in 0.8s on the same key, so it is second, not first.
# MEASURED ON THIS INSTALLATION (2026-10): the key lists gemini-3.8-flash and
# gemini-3.5-flash, and `gemini-2.0-flash` reports a 404 naming gemini-3.8-flash
# as its replacement. Every text model here shares ONE free-tier counter:
#
#     quotaId: GenerateRequestsPerDayPerProjectPerModel-FreeTier
#     quotaValue: 20 requests/day per model
#
# So trying more model names does not buy more requests — it spends the same
# budget on more 429s. The chain is short for that reason, and the first name
# that has quota keeps being used (see _preferred).
MODELS = (
    "gemini-3.8-flash",
    "gemini-3.5-flash",
)

# A free-tier 429 is a fact about the day, not a transient blip: the retry
# delay measured was ~12 hours. Waiting is pointless and retrying in a loop is
# worse (it spends the next day's budget too), so a 429 stops the chain at
# once and the caller uses its deterministic fallback.

_lock = threading.Lock()
_preferred: Optional[str] = None
_reported: set[str] = set()

# True when the last call failed on quota rather than on anything else. The
# status surface reads it, so the user learns WHY there is no model answer.
_quota_exhausted = False


def _api_key() -> str:
    """The Gemini key, from the project's config/api_keys.json.

    `parents[1]` is the project root: this file is core/llm.py, so parents[0] is
    core/. The first version used parents[2], which pointed one directory ABOVE
    the project (…/Jarvis/config rather than …/Jarvis/Jarvis/config) and
    silently reported "no key" while the key was present and working.
    """
    from core.secrets import get as _secret
    return _secret("gemini_api_key")


def _is_quota(exc: Exception) -> bool:
    """True for a rate/quota answer (429 / RESOURCE_EXHAUSTED).

    Checked by text, not by exception class: the SDK wraps server answers in
    ClientError, and the class is the same for a 400 as for a 429.
    """
    text = f"{type(exc).__name__} {exc}".upper()
    return any(marker in text for marker in ("429", "RESOURCE_EXHAUSTED", "QUOTA"))


def _nvidia_fallback(prompt: str, system: str, timeout: int,
                     temperature: float) -> Optional[str]:
    """Use configured NVIDIA NIM after Gemini fails; never expose credentials."""
    try:
        from intelligence.config import load_settings
        from intelligence.types import ChatRequest, Message

        provider = load_settings().by_id().get("nvidia")
        if provider is None or not provider.configured:
            return None
        provider.timeout = max(1, min(int(timeout), 30))
        model = provider.default_model_hint
        if not model:
            return None
        result = provider.complete(ChatRequest(
            messages=(Message("user", prompt),), system=system,
            max_tokens=1024, temperature=temperature), model)
        return result.text.strip() or None
    except Exception as exc:
        if _once("nvidia-fallback"):
            print(f"[LLM] NVIDIA fallback unavailable: {type(exc).__name__}: {str(exc)[:160]}")
        return None


def available() -> bool:
    key = _api_key()
    return bool(key) and not key.upper().startswith("PASTE_YOUR")


def _once(key: str) -> None:
    """Report a given problem once per process, not once per call."""
    with _lock:
        if key in _reported:
            return
        _reported.add(key)


def ask(prompt: str, system: str = "", timeout: int = 90,
        temperature: float = 0.2) -> Optional[str]:
    """One completion as text. None on any failure — callers must have a fallback.

    `system` is prepended rather than passed as a system_instruction: the
    Computer Use prompts already carry their own role framing, and one string
    keeps the call sites identical whether the text comes from Gemini or from
    the coding client.
    """
    global _preferred, _quota_exhausted

    if not available():
        fallback = _nvidia_fallback(prompt, system, timeout, temperature)
        if fallback:
            return fallback
        if _once("nokey"):
            print("[LLM] Gemini is not configured and NVIDIA fallback is unavailable.")
        return None

    try:
        from google import genai
        from google.genai import types as types_module
    except Exception as exc:
        fallback = _nvidia_fallback(prompt, system, timeout, temperature)
        if fallback:
            return fallback
        if _once("nosdk"):
            print(f"[LLM] google-genai is not installed ({exc}); NVIDIA fallback unavailable.")
        return None

    key = _api_key()
    body = f"{system}\n\n{prompt}" if system else prompt
    order = ([_preferred] if _preferred else []) + [m for m in MODELS if m != _preferred]
    last_error: Optional[Exception] = None

    try:
        client = genai.Client(
            api_key=key,
            http_options={
                "timeout": max(1000, min(int(timeout), 120) * 1000),
                "api_version": "v1beta",
            },
        )
    except Exception as exc:
        fallback = _nvidia_fallback(prompt, system, timeout, temperature)
        if fallback:
            return fallback
        print(f"[LLM] Could not create a Gemini client; NVIDIA fallback unavailable: {exc}")
        return None

    # One pass over the chain. A second pass was here earlier, justified by
    # a flaky observation that turned out to be the free-tier DAILY quota
    # (GenerateRequestsPerDayPerProjectPerModel-FreeTier: 20/day, measured
    # reset ~12h). Waiting and retrying a daily quota does not clear it; it
    # just burns the remaining requests faster. A 429 stops the chain at once
    # and the caller uses its deterministic fallback.
    last_error = None
    for model in order:
        try:
            response = client.models.generate_content(
                model=model,
                contents=body,
                # A config is passed ONLY to switch automatic function calling
                # off. Omitting it makes the SDK print a warning to stderr on
                # every single call ("Direct use of AFC is not recommended"),
                # which in this project's console reads like a traceback.
                config=types_module.GenerateContentConfig(
                    automatic_function_calling=types_module.AutomaticFunctionCallingConfig(
                        disable=True,
                    ),
                ),
            )
            text = (getattr(response, "text", "") or "").strip()
            if text:
                with _lock:
                    _preferred = model
                    _quota_exhausted = False
                return text
            last_error = RuntimeError("empty response")
        except Exception as exc:
            last_error = exc
            if _is_quota(exc):
                # Daily free-tier quota: every text model shares the counter,
                # so trying more names only spends more 429s.
                break
            continue

    exhausted = bool(last_error is not None and _is_quota(last_error))
    with _lock:
        _quota_exhausted = exhausted
    nvidia_answer = _nvidia_fallback(prompt, system, timeout, temperature)
    if nvidia_answer:
        return nvidia_answer
    if _once("allfailed"):
        if exhausted:
            print("[LLM] Gemini quota is used up; NVIDIA was unavailable too. "
                  "Computer Use will use its deterministic fallback.")
        else:
            print(f"[LLM] Gemini unreachable; last error: "
                  f"{type(last_error).__name__}: {str(last_error)[:140]}")
    return None


def describe() -> str:
    """A short, honest line for the settings/status surface."""
    if not available():
        try:
            from core.secrets import has
            if has("nvidia_api_key"):
                return "Gemini is not configured; NVIDIA NIM is tried before local fallback."
        except Exception:
            pass
        return "Gemini is not configured (no API key); deterministic fallback only."
    if _quota_exhausted:
        try:
            from core.secrets import has
            if has("nvidia_api_key"):
                return "Gemini quota used; NVIDIA NIM is tried before local fallback."
        except Exception:
            pass
        return "Gemini quota used; features use their deterministic fallback."
    return f"Gemini ({_preferred or MODELS[0]}) with {len(MODELS) - 1} fallback model(s)."

