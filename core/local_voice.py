"""Push-to-talk speech recognition that never sends microphone audio online.

An explicitly configured Vosk model takes priority. Packaged builds also carry
the project's small English model so offline recognition works out of the box.
"""
from __future__ import annotations

import json
import queue
import threading
import time
from functools import lru_cache
from pathlib import Path
from typing import Callable


def resolve_vosk_model_path(configured: str | None = None,
                            resource_root: Path | None = None) -> Path | None:
    """Prefer a valid user model, then use the model bundled with JARVIS."""
    if configured is None:
        try:
            from memory.config_manager import load_api_keys
            configured = str(load_api_keys().get("vosk_model_path") or "").strip()
        except Exception:
            configured = ""
    if configured:
        selected = Path(configured).expanduser()
        if selected.is_dir():
            return selected
    if resource_root is None:
        from core.paths import RESOURCE_ROOT
        resource_root = RESOURCE_ROOT
    bundled = resource_root / "models" / "vosk-model-small-en-us-0.15"
    return bundled if bundled.is_dir() else None


def readiness() -> str:
    """Return an actionable setup error, or an empty string when ready."""
    if resolve_vosk_model_path() is None:
        return (
            "No offline Vosk model is available. Add a model folder and set "
            "vosk_model_path in Settings."
        )
    try:
        import vosk  # noqa: F401
        import sounddevice  # noqa: F401
    except Exception as exc:
        return f"Offline voice dependencies are unavailable: {exc}"
    return ""


@lru_cache(maxsize=2)
def _load_vosk_model(model_path: str):
    """Keep the selected offline recognizer model warm between voice turns."""
    from vosk import Model
    return Model(model_path)


def transcribe_push_to_talk(stop_event: threading.Event,
                            on_state: Callable[[str], None] | None = None,
                            max_seconds: float = 20.0) -> str:
    """Record from the default mic until silence/stop, then transcribe locally."""
    model_path = resolve_vosk_model_path()
    if model_path is None:
        raise RuntimeError(readiness())
    try:
        from vosk import KaldiRecognizer
        import sounddevice as sd
        import numpy as np
    except Exception as exc:
        raise RuntimeError(f"Offline voice dependencies are unavailable: {exc}") from exc

    if on_state:
        on_state("LISTENING")
    # Loading Vosk's acoustic model can take several seconds. Reuse it across
    # turns; each recording still gets its own recognizer and audio queue.
    model = _load_vosk_model(str(model_path.resolve()))
    recognizer = KaldiRecognizer(model, 16000)
    chunks: queue.Queue[bytes] = queue.Queue(maxsize=32)
    selected = None
    try:
        from memory.config_manager import get_input_device
        from core.audio_devices import resolve, first_working
        configured_device = get_input_device()
        selected = resolve(configured_device, "input") if configured_device else None
        # Match the always-listening path: do not silently fall back to
        # sounddevice's default (which can be invalid on Windows). Resolve an
        # actual microphone that JARVIS has verified can carry input audio.
        if selected is None:
            selected = first_working("input")
    except Exception:
        selected = None

    def callback(indata, _frames, _time_info, status):
        # PortAudio can report an input overflow alongside a valid block.
        # Preserve that audio; dropping every flagged block can erase short
        # utterances on busy or virtual devices.
        try:
            chunks.put_nowait(bytes(indata))
        except queue.Full:
            pass

    audio: list[bytes] = []
    started_at = time.monotonic()
    speech_started = 0.0
    last_voice = 0.0
    with sd.InputStream(samplerate=16000, channels=1, dtype="int16", device=selected,
                        blocksize=3200, callback=callback):
        while not stop_event.is_set() and time.monotonic() - started_at < max_seconds:
            try:
                chunk = chunks.get(timeout=0.15)
            except queue.Empty:
                continue
            audio.append(chunk)
            samples = np.frombuffer(chunk, dtype=np.int16)
            rms = float(np.sqrt(np.mean(samples.astype(np.float32) ** 2))) if samples.size else 0
            now = time.monotonic()
            if rms >= 260:
                if not speech_started:
                    speech_started = now
                last_voice = now
            elif speech_started and now - last_voice >= 1.0:
                break

    if not audio:
        return ""
    if on_state:
        on_state("THINKING")
    final = ""
    for chunk in audio:
        if recognizer.AcceptWaveform(chunk):
            final += " " + str(json.loads(recognizer.Result()).get("text") or "")
    final += " " + str(json.loads(recognizer.FinalResult()).get("text") or "")
    return " ".join(final.split())
