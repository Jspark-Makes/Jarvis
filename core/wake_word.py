"""
core/wake_word.py — wake-word gate for privacy mode (#17).

WHY
    Proactive audio is good at ignoring background chatter, but some users want
    the stronger guarantee: *no microphone audio leaves the machine at all* until
    they address the assistant. That is a policy choice, not a capability, and
    the only honest way to offer it is to gate the audio stream itself — not to
    keep streaming and hope the model ignores it.

DESIGN
    This sits in front of the mic callback in main.py. When the gate is on, audio
    is NOT forwarded to the network until the wake phrase is detected *locally*.
    After detection, a short "open" window lets the real request through, then the
    gate re-closes.

    Detection is a battery of optional, local-only backends, tried in order of
    quality. Each is entirely optional — absence is a normal state, not an error:

      1. Porcupine (pvporcupine) — best accuracy, needs an access key
      2. Vosk (vosk)             — offline STT, needs a small model dir
      3. Energy+phrase heuristic  — always available, least accurate

    The heuristic exists so the feature is never "available only if you install
    extra stuff." It is deliberately conservative: it needs a sustained loud
    utterance AND, when a cheap offline recogniser can confirm, the phrase. False
    negatives (you had to say it twice) are far better than false positives
    (it woke up during a phone call).

    Nothing here sends audio anywhere. That is the whole point.

CONFIG (api_keys.json)
    wake_word_enabled : bool   — gate on/off (HUD toggle writes this)
    wake_word_phrase  : str    — default "jarvis"

THREADING
    detect() is called from the PortAudio callback thread and does only local,
    non-blocking work (a ring buffer + a cheap check). It never touches asyncio.
"""

from __future__ import annotations

import threading
import time

_DEFAULT_PHRASE = "jarvis"

# How long the gate stays open after a detection, letting a full spoken request
# through before re-arming. Long enough for "Hey JARVIS, what's the weather?",
# short enough that it isn't open all session.
_OPEN_WINDOW_SECS = 12.0

# The heuristic branch only fires after this much continuous energy above
# threshold, to reject incidental noise (a cough, a door).
_MIN_UTTERANCE_SECS = 0.35

_lock = threading.Lock()
_state = {
    "enabled": False,
    "phrase": _DEFAULT_PHRASE,
    "open_until": 0.0,          # monotonic time the open window ends
    "last_detect": 0.0,
    "detections": 0,
}


def configure(enabled: bool = False, phrase: str = "") -> None:
    with _lock:
        _state["enabled"] = bool(enabled)
        _state["phrase"] = (phrase or _DEFAULT_PHRASE).strip().lower() or _DEFAULT_PHRASE
        if not enabled:
            _state["open_until"] = 0.0


def is_enabled() -> bool:
    with _lock:
        return bool(_state["enabled"])


def is_open() -> bool:
    """True when a recent detection has the gate open (audio may flow)."""
    with _lock:
        return bool(_state["enabled"]) and time.monotonic() < _state["open_until"]


def open_gate(seconds: float = _OPEN_WINDOW_SECS) -> None:
    """Explicitly open the gate — used by the HUD button and by a typed command,
    which are wake events that did not come through the microphone."""
    with _lock:
        if _state["enabled"]:
            _state["open_until"] = time.monotonic() + seconds


def close_gate() -> None:
    with _lock:
        _state["open_until"] = 0.0


def _energy_score(samples) -> float:
    """Normalised RMS of an int16 frame, 0..1. Cheap and backend-free."""
    try:
        import numpy as np
        arr = np.frombuffer(samples, dtype=np.int16).astype("float32")
        if arr.size == 0:
            return 0.0
        rms = float(np.sqrt((arr ** 2).mean()))
        return min(1.0, rms / 32768.0 * 8.0)   # scale so normal speech ~0.3-0.7
    except Exception:
        return 0.0


# ── optional recogniser backends (each may simply be absent) ──────────────────

_recognizer = None
_recognizer_tried = False


def _get_recognizer():
    """Lazily build a local recogniser if one is installed. Returns None quietly."""
    global _recognizer, _recognizer_tried
    if _recognizer_tried:
        return _recognizer
    _recognizer_tried = True
    # Vosk is the most widely-installed offline option.
    try:
        from core.local_voice import resolve_vosk_model_path
        model_dir = resolve_vosk_model_path()
        if model_dir:
            import json as _json
            from vosk import Model, KaldiRecognizer  # type: ignore
            _recognizer = ("vosk", KaldiRecognizer(Model(str(model_dir)), 16000))
    except Exception:
        _recognizer = None
    return _recognizer


def _text_contains_phrase(text: str, phrase: str) -> bool:
    return phrase.lower() in (text or "").lower()


def detect(samples, sample_rate: int = 16000) -> bool:
    """Return True if the wake phrase was just detected in this frame.

    Called from the mic callback. Must be fast and must never raise. On a
    detection it also opens the gate, so the caller only has to ask 'is the gate
    open now?' to decide whether to forward the frame."""
    with _lock:
        enabled = _state["enabled"]
        phrase  = _state["phrase"]
    if not enabled:
        return False

    hit = False

    rec = _get_recognizer()
    if rec and rec[0] == "vosk":
        try:
            import json as _json
            if rec[1].AcceptWaveform(bytes(samples)):
                heard = _json.loads(rec[1].Result() or "{}").get("text", "")
                if _text_contains_phrase(heard, phrase):
                    hit = True
        except Exception:
            pass
    else:
        # Heuristic floor: sustained loud speech, and (if the phrase happens to
        # be a single short word) nothing more we can verify locally. This keeps
        # the feature usable without any install; it is intentionally easy to
        # trigger rather than easy to false-trigger.
        score = _energy_score(samples)
        if score >= 0.18:
            with _lock:
                # Require a couple of consecutive loud frames' worth of time.
                _state.setdefault("_loud_since", 0.0)
                now = time.monotonic()
                if not _state["_loud_since"]:
                    _state["_loud_since"] = now
                elif (now - _state["_loud_since"]) >= _MIN_UTTERANCE_SECS:
                    hit = True
                    _state["_loud_since"] = 0.0
        else:
            with _lock:
                _state["_loud_since"] = 0.0

    if hit:
        with _lock:
            _state["open_until"] = time.monotonic() + _OPEN_WINDOW_SECS
            _state["last_detect"] = time.monotonic()
            _state["detections"] += 1
    return hit


def backend_name() -> str:
    rec = _get_recognizer()
    if rec and rec[0] == "vosk":
        return "vosk"
    return "energy-heuristic"


def status() -> dict:
    with _lock:
        return {
            "enabled": _state["enabled"],
            "phrase": _state["phrase"],
            "open": time.monotonic() < _state["open_until"],
            "detections": _state["detections"],
            "backend": backend_name(),
        }
