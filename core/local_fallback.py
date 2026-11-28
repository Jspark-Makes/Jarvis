"""
core/local_fallback.py — local model fallback for tool calling (#19).

WHY
    "Graceful fallback (DDG when Gemini quota is out)" covered search and nothing
    else. If the Live connection itself fails — quota exhausted, no network, an
    API outage — JARVIS went mute. Every other capability, all local and all
    intact, sat behind a cloud connection that wasn't there.

    This is the "total digital autonomy" claim made real: when the cloud dies,
    the assistant shrugs and keeps working. Voice quality drops (the local model
    does not do native audio), but *function* does not.

WHAT IT DOES
    When the Live session has failed a threshold number of times in a row, text
    input is routed here instead:
        1. the typed/spoken command + tool declarations + a short system prompt
           go to a LOCAL model over HTTP (Ollama's /api/chat, or any
           OpenAI-compatible endpoint),
        2. the local model emits a tool call as JSON,
        3. main.py runs it through the SAME _execute_tool dispatch it uses for
           Gemini's calls,
        4. the result is spoken by the local TTS path.

    The key property: the tool-call schema is identical, so the dispatch side
    needs no knowledge of which model produced the call.

DELIBERATE LIMITS
    * Text, not voice. A local 7B model on CPU cannot do real-time duplex audio;
      pretending otherwise would produce a worse experience than a clean
      degradation. Input is whatever text the user types (or an optional local
      STT pass), output is the existing TTS.
    * Tool-calling only. It does not try to hold a conversation or do vision.
    * Entirely optional. No Ollama installed → is_available() is False → the
      caller behaves exactly as before. This module never becomes a hard
      dependency.

    Endpoint is configurable (`local_llm_base` in api_keys.json); defaults to the
    Ollama convention on localhost. Nothing leaves the machine.
"""

from __future__ import annotations

import json
import urllib.request
import urllib.error
from typing import Optional


_DEFAULT_BASE  = "http://127.0.0.1:11434"      # Ollama convention
_DEFAULT_MODEL = "llama3.1"                    # a model with decent tool calling
_TIMEOUT       = 60


def _config() -> tuple[str, str]:
    try:
        from memory.config_manager import load_api_keys
        cfg = load_api_keys()
        base  = str(cfg.get("local_llm_base") or _DEFAULT_BASE).rstrip("/")
        model = str(cfg.get("local_llm_model") or _DEFAULT_MODEL)
        return base, model
    except Exception:
        return _DEFAULT_BASE, _DEFAULT_MODEL


def is_available() -> bool:
    """True when a local model server answers. Cheap, and never raises.

    Any failure (no Ollama, port closed, slow) means 'not available' and the
    caller keeps its normal cloud path — this must never be the reason the app
    hangs."""
    base, _ = _config()
    req = urllib.request.Request(f"{base}/api/tags", method="GET")
    try:
        with urllib.request.urlopen(req, timeout=2.0) as resp:
            return 200 <= resp.status < 300
    except Exception:
        # Also accept an OpenAI-compatible /v1/models endpoint.
        try:
            req2 = urllib.request.Request(f"{base}/v1/models", method="GET")
            with urllib.request.urlopen(req2, timeout=2.0) as resp:
                return 200 <= resp.status < 300
        except Exception:
            return False


def _tool_schema(tool_declarations: list[dict]) -> list[dict]:
    """Convert our Gemini-style declarations into OpenAI/Ollama tool schema.

    The parameters block is already JSON-Schema-shaped, so this is a rename, not
    a translation — one shape, two consumers."""
    out = []
    for d in tool_declarations or []:
        out.append({
            "type": "function",
            "function": {
                "name": d.get("name", ""),
                "description": d.get("description", ""),
                "parameters": d.get("parameters") or {"type": "OBJECT", "properties": {}},
            },
        })
    return out


def _system_prompt() -> str:
    """Short, imperative, and about tool use only.

    A local model is smaller and will follow a long, nuanced prompt far worse
    than Gemini does, so this is deliberately terse: call a tool when the request
    maps to one, otherwise answer briefly. Personality lives in the cloud path."""
    return (
        "You are a local assistant controlling a computer through tools. "
        "When the user's request matches a tool, call it with correct arguments. "
        "If no tool fits, answer in one short sentence. "
        "Never invent tool results."
    )


def complete_with_tools(user_text: str, tool_declarations: list[dict],
                        history: Optional[list[dict]] = None) -> dict:
    """Ask the local model for a reply, possibly including a tool call.

    Returns one of:
        {"type": "tool_call", "name": str, "args": dict, "text": str}
        {"type": "text",      "text": str}
        {"type": "error",     "text": str}     # caller surfaces this and moves on
    """
    base, model = _config()
    messages = [{"role": "system", "content": _system_prompt()}]
    for turn in (history or [])[-8:]:         # keep it small for a local context
        if isinstance(turn, dict) and turn.get("role") in ("user", "assistant"):
            messages.append({"role": turn["role"], "content": str(turn.get("content", ""))[:2000]})
    messages.append({"role": "user", "content": user_text})

    body = {
        "model": model,
        "messages": messages,
        "tools": _tool_schema(tool_declarations),
        "stream": False,
    }
    req = urllib.request.Request(
        f"{base}/api/chat",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        return {"type": "error", "text": f"Local model unavailable: {e}"}

    return _parse_ollama_response(payload)


def _parse_ollama_response(payload: dict) -> dict:
    """Extract a tool call or text from an Ollama /api/chat response."""
    msg = (payload or {}).get("message") or {}
    calls = msg.get("tool_calls") or []

    if calls:
        call = calls[0] or {}
        fn = call.get("function") or {}
        name = fn.get("name", "")
        raw_args = fn.get("arguments")
        # Ollama returns arguments as a dict already; OpenAI-compatible servers
        # return a JSON string. Accept both.
        if isinstance(raw_args, str):
            try:
                args = json.loads(raw_args) if raw_args.strip() else {}
            except Exception:
                args = {}
        else:
            args = raw_args if isinstance(raw_args, dict) else {}
        return {"type": "tool_call", "name": name, "args": args,
                "text": msg.get("content") or ""}

    text = (msg.get("content") or "").strip()
    if text:
        return {"type": "text", "text": text}
    return {"type": "error", "text": "Local model returned nothing usable."}


def format_result_for_speech(tool_name: str, result: str) -> str:
    """A short instruction the TTS layer speaks, phrased like JARVIS would.

    Kept here so the fallback path reads the same as the cloud path once the tool
    returns — the user should not be able to tell which model drove the call."""
    return (
        f"Speak the following result to the user naturally, in their language, "
        f"in one or two short sentences. Do not mention tools or models.\n\n"
        f"{result}"
    )
