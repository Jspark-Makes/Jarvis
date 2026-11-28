# Shared LLM helper for the mind subsystem.



from __future__ import annotations
import json
import re
_JSON_BLOCK = re.compile(r"\{.*\}", re.DOTALL)

def ask(system: str, user: str, timeout: int = 90) -> str:
    """Free-form completion. Returns '' when no local model is available.

    JARVIS runs cloud-only (Gemini Live for voice, OpenRouter for coding), so
    this reports unavailability rather than probing or starting a local server.
    The signature is unchanged from the local-model version, so the callers
    below (and theirs) did not have to change when that backend went away.
    """
    return ""

def ask_json(system: str, user: str, timeout: int = 90) -> dict:
    """Completion that must yield a JSON object. Returns {} on any failure."""
    raw = ask(system, user, timeout=timeout)
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except Exception:
        pass
    match = _JSON_BLOCK.search(raw)
    if not match:
        return {}
    try:
        return json.loads(match.group(0))
    except Exception:
        return {}

def available() -> bool:
    """Cheap probe: can a local model answer a one-word prompt?"""
    # JARVIS runs cloud-only (Gemini Live for voice, OpenRouter for coding), so
    # no local model backend is configured. This stays False and the mind layer
    # keeps its normal cloud path; nothing here probes or starts a local server.
    return False
