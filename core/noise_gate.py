"""
core/noise_gate.py — adaptive background-noise suppression in front of the mic.

WHY
    The Live API has "proactive audio", which is good at deciding *whether to
    reply*, but it is not the same thing as ignoring background noise. A fan, a
    fridge hum, traffic, a TV in the next room — all of that is still streamed to
    the network, still costs tokens, and still nudges the model toward responding
    when it shouldn't. The only honest place to fix that is before the audio
    leaves the machine: decide locally which frames are speech and forward only
    those.

    This is the same philosophy as core/wake_word.py (a local gate in front of
    the mic callback), but the goal here is different: instead of waiting for a
    wake phrase, we continuously separate "someone is talking to me" from "the
    room is just being a room".

DESIGN
    Per-frame, cheap, and never blocking — it runs on the PortAudio callback
    thread, so every operation is O(block size) on int16 data.

        raw mic frame
             │
             ├─ 1. Update noise floor from this frame IF it looks like noise
             │     (slow EMA that only tracks downward / on quiet frames, so a
             │      sustained voice does not raise the floor and get filtered out)
             │
             ├─ 2. Speech test: frame RMS must exceed (noise_floor * margin)
             │     AND a simple zero-crossing-rate / spectral-flatness check must
             │     look voice-like rather than a steady tone or click
             │
             ├─ 3. Hangover: once speech starts, keep the gate open for
             │     _HANGOVER_SECS of quiet so the tail of a sentence and the gap
             │     between words are not chopped off
             │
             └─ 4. Return True (forward) / False (drop)

    The noise floor is *learned*, not configured. On startup it calibrates from
    the first couple of seconds, then keeps adapting — so a room that gets louder
    when a window opens is handled without the user touching a setting.

    Two knobs are exposed, both with sane defaults:
        aggressiveness : 0.0 (permissive, keep almost everything) .. 1.0
                         (strict, only loud clear speech gets through)
        enabled        : master on/off (HUD toggle)

    Non-speech policy: a frame that fails the test is DROPPED, not forwarded.
    The HUD waveform is still fed by the caller so the user can see the mic is
    working — silence on the waveform would look like a broken microphone.

CONFIG (api_keys.json)
    noise_gate_enabled   : bool   — master switch (default True)
    noise_gate_level     : float  — aggressiveness 0..1 (default 0.5)

THREADING
    process() is called from the PortAudio callback thread. It takes a lock only
    for the small state reads/writes and never touches asyncio or the network.
"""

from __future__ import annotations

import threading
import time
import os

import numpy as np

# ── Tunables ──────────────────────────────────────────────────────────────────
# A frame is speech only if its RMS is this many times the learned noise floor.
# Scaled by aggressiveness: 0.0 → 1.6x (permissive), 1.0 → 4.0x (strict).
_MARGIN_MIN = 1.6
_MARGIN_MAX = 4.0

# Absolute RMS floor. Nothing below this is ever forwarded, regardless of the
# learned noise floor — the room's own silence (dither, self-noise) must never
# be mistaken for speech when the floor happens to be learned very low.
_ABS_MIN_RMS = 90.0

# How long the gate stays open after the last speech-like frame. Lets the tail
# of a sentence and the natural gaps between words through without clipping.
_HANGOVER_SECS = 0.45

# Consecutive speech-like frames required before the gate opens. Rejects a single
# click, keypress or door thud — a real syllable lasts several frames at the
# block sizes we use (512 samples @ 16 kHz ≈ 32 ms).
_MIN_SPEECH_FRAMES = 2

# Noise-floor adaptation rate. Slow, and it only ever moves toward quieter
# frames, so a person talking for a minute cannot "train" the floor upward and
# then be filtered out when they stop.
_FLOOR_RISE_ALPHA = 0.02    # allow the floor to drift up very slowly
_FLOOR_FALL_ALPHA = 0.25    # drop the floor quickly when the room goes quiet

# Calibration: the first N frames estimate the initial noise floor. Counted in
# FRAMES, not wall-clock seconds: frames arrive at a fixed block size from the
# audio callback, so a frame count is exact and does not depend on how fast the
# host happens to be delivering them. At 512 samples @ 16 kHz (≈32 ms/frame),
# 48 frames ≈ 1.5 s.
_CALIBRATE_FRAMES = 48

# Far-field presets. JARVIS_MIC_MODE=far makes the gate almost transparent so
# a voice across the room is forwarded: lower absolute floor, gentler margin,
# longer hangover (speech tails from farther away arrive quieter and later).
_FAR_MODE = os.environ.get("JARVIS_MIC_MODE", "near").strip().lower() == "far"
if _FAR_MODE:
    _ABS_MIN_RMS = 40.0
    _HANGOVER_SECS = 0.8
    _FAR_MARGIN_MIN = 1.1   # margin floor/ceiling override when far
    _FAR_MARGIN_MAX = 2.2
    _FAR_FLOOR_CAP = 250.0  # learned floor is clamped below this in far mode


_lock = threading.Lock()
_state = {
    "enabled": True,
    "aggressiveness": 0.5,
    "noise_floor": 0.0,
    "calibrated": False,
    "calib_sum": 0.0,
    "calib_count": 0,
    "speech_frames": 0,
    "open_until": 0.0,
    "last_open": 0.0,
    "forwarded": 0,
    "dropped": 0,
}


# ── Configuration ─────────────────────────────────────────────────────────────

def configure(enabled: bool | None = None, aggressiveness: float | None = None) -> None:
    """Set the gate's master switch and/or aggressiveness (0..1).

    Either argument may be omitted; only the values provided are changed. Called
    at session start from main.py and live from the HUD toggle.
    """
    with _lock:
        if enabled is not None:
            _state["enabled"] = bool(enabled)
            if not enabled:
                # Gate off → open immediately so nothing is withheld.
                _state["open_until"] = time.monotonic() + 1e9
        if aggressiveness is not None:
            try:
                a = float(aggressiveness)
            except (TypeError, ValueError):
                a = 0.5
            _state["aggressiveness"] = max(0.0, min(1.0, a))


def is_enabled() -> bool:
    with _lock:
        return bool(_state["enabled"])


def reset() -> None:
    """Forget the learned floor and re-calibrate. Used when the mic changes, since
    a different microphone has a completely different noise character."""
    with _lock:
        _state["noise_floor"] = 0.0
        _state["calibrated"] = False
        _state["calib_sum"] = 0.0
        _state["calib_count"] = 0
        _state["speech_frames"] = 0
        _state["open_until"] = 0.0


# ── Core test ─────────────────────────────────────────────────────────────────

def _rms(samples) -> float:
    """Root-mean-square of an int16 frame, as a float. 0.0 on empty/invalid."""
    try:
        arr = np.frombuffer(samples, dtype=np.int16)
        if arr.size == 0:
            return 0.0
        x = arr.astype(np.float32)
        return float(np.sqrt(np.mean(x * x)))
    except Exception:
        return 0.0


def _zero_crossing_rate(samples) -> float:
    """Fraction of adjacent samples that change sign, 0..1.

    A crude but effective voice/tone discriminator: human speech wanders across
    zero constantly (ZCR ~0.05–0.30); a steady hum, whistle or fan whine sits at
    a near-constant frequency, and a click is a single spike. Used only as a
    secondary check after the energy test passes, so a mis-tuned ZCR cannot
    silence the user on its own.
    """
    try:
        arr = np.frombuffer(samples, dtype=np.int16).astype(np.float32)
        if arr.size < 2:
            return 0.0
        arr = arr - float(arr.mean())
        signs = np.signbit(arr)
        crossings = int(np.count_nonzero(signs[1:] != signs[:-1]))
        return crossings / float(arr.size - 1)
    except Exception:
        return 0.0


def process(samples, sample_rate: int = 16000) -> bool:
    """Decide whether this mic frame should be forwarded to the network.

    Returns True to forward (speech / hangover), False to drop (noise).
    Must be fast and must never raise — it runs on the audio callback thread.
    """
    try:
        with _lock:
            enabled = _state["enabled"]
            aggressiveness = _state["aggressiveness"]

        # Gate disabled → everything flows. This is the "always listening, no
        # filtering" path the user gets if they turn the feature off.
        if not enabled:
            return True

        now = time.monotonic()
        level = _rms(samples)

        with _lock:
            # ── 1. Calibration: average the first _CALIBRATE_FRAMES frames ──
            if not _state["calibrated"]:
                _state["calib_sum"] += level
                _state["calib_count"] += 1
                if _state["calib_count"] >= _CALIBRATE_FRAMES:
                    avg = _state["calib_sum"] / max(1, _state["calib_count"])
                    # Only trust calibration if the room was actually quiet; if
                    # the user started talking immediately, fall back to a low
                    # floor and let the adaptive EMA sort it out.
                    _state["noise_floor"] = min(avg, _FAR_FLOOR_CAP if _FAR_MODE else 400.0)
                    _state["calibrated"] = True
                # While calibrating, be permissive — never drop the user's first
                # sentence just because the floor isn't known yet.
                _state["forwarded"] += 1
                return True

            floor = _state["noise_floor"]

            # ── 2. Speech test ────────────────────────────────────────────────
            if _FAR_MODE:
                margin = _FAR_MARGIN_MIN + (_FAR_MARGIN_MAX - _FAR_MARGIN_MIN) * aggressiveness
            else:
                margin = _MARGIN_MIN + (_MARGIN_MAX - _MARGIN_MIN) * aggressiveness
            threshold = max(floor * margin, _ABS_MIN_RMS)
            energy_ok = level >= threshold

            # Secondary check: voice-like zero-crossing rate. Skipped when the
            # frame is well above threshold (clearly loud speech) so a quiet or
            # husky voice is never rejected by this alone.
            voice_like = True
            if energy_ok and level < threshold * 2.0:
                zcr = _zero_crossing_rate(samples)
                voice_like = 0.02 <= zcr <= 0.45

            is_speech = energy_ok and voice_like and level >= _ABS_MIN_RMS

            # ── 3. Debounce + hangover ────────────────────────────────────────
            if is_speech:
                _state["speech_frames"] += 1
                if _state["speech_frames"] >= _MIN_SPEECH_FRAMES:
                    _state["open_until"] = now + _HANGOVER_SECS
                    _state["last_open"] = now
            else:
                _state["speech_frames"] = 0

            forward = now < _state["open_until"]

            # ── 4. Adapt the noise floor ──────────────────────────────────────
            # Only adapt on frames we are NOT forwarding, so a sustained voice
            # cannot raise the floor and then get filtered out. Rise slowly,
            # fall quickly — a room that suddenly goes quiet is trusted at once.
            if not forward:
                if level > floor:
                    _state["noise_floor"] = floor + (level - floor) * _FLOOR_RISE_ALPHA
                else:
                    _state["noise_floor"] = floor + (level - floor) * _FLOOR_FALL_ALPHA
                # Keep the floor inside sensible bounds. In far mode the cap is
                # much lower: a loud room must not climb into the range where a
                # distant voice lives.
                _state["noise_floor"] = max(0.0, min(
                    _state["noise_floor"],
                    _FAR_FLOOR_CAP if _FAR_MODE else 3000.0))

            if forward:
                _state["forwarded"] += 1
            else:
                _state["dropped"] += 1
            return forward

    except Exception:
        # A gate failure must never silence the microphone. Fail open.
        return True


def status() -> dict:
    with _lock:
        return {
            "enabled": _state["enabled"],
            "aggressiveness": _state["aggressiveness"],
            "noise_floor": round(_state["noise_floor"], 1),
            "calibrated": _state["calibrated"],
            "forwarded": _state["forwarded"],
            "dropped": _state["dropped"],
        }