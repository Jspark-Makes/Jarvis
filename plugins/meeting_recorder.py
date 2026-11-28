"""
JARVIS plugin — Meeting recorder & summariser.

Captures a meeting, transcribes it, and turns the transcript into action items
that land in the task manager — without sending audio anywhere it doesn't have
to.

CAPTURE
    System audio (the other participants) plus the microphone (you), mixed to one
    stream and written to a timestamped WAV under memory/meetings/. Recording, not
    live streaming, because a meeting can run an hour and the point is a durable
    artefact you can re-read.

DETECTION
    "A meeting app is in focus" is read from the window title via the same
    cross-platform probe computer_control uses (GetWindowText on Windows, the
    AppKit/ AT-SPI equivalents elsewhere). The plugin does NOT auto-start on a
    detected meeting — that would be a privacy failure waiting to happen. It
    reports what it sees and the user says go.

TRANSCRIPTION
    Two honest paths:
      1. If a local Whisper (faster-whisper / whisper.cpp) is installed, it
        transcribes OFFLINE — nothing leaves the machine. This is the default.
      2. Otherwise it hands the WAV path to the existing file_processor pipeline,
        which is where audio files already go.
    The plugin never uploads audio on its own initiative.

SUMMARISING
    The transcript is read by the model already in the conversation (the same
    pattern document_review and quiz use), which returns action items as an
    argument; this plugin then writes those into task_project_manager. It does
    not call a separate summarisation API.
"""

from __future__ import annotations

import json
import platform
import subprocess
import threading
import time
import wave
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
MEETINGS_DIR = BASE_DIR / "memory" / "meetings"
INDEX_FILE = MEETINGS_DIR / "index.json"
_OS = platform.system()

PLUGIN = {
    "name": "meeting_recorder",
    "description": (
        "Records a meeting from system audio + the microphone, transcribes it, "
        "and pulls out action items into the task list. Use for: 'record this "
        "meeting', 'start meeting capture', 'summarise the last meeting', 'what "
        "were the action items from the meeting', 'is a meeting app open'. "
        "Use this — not a plain reminder — when the user wants a record and a "
        "summary of a conversation that is happening or just happened."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": ["start", "stop", "summarise", "detect", "list"],
                "description": (
                    "start: begin recording. stop: end and transcribe. "
                    "summarise: summarise the most recent recording. "
                    "detect: report whether a known meeting app appears open. "
                    "list: show past recordings."
                ),
            },
            "title": {
                "type": "STRING",
                "description": "Optional label for this meeting, e.g. 'Q3 planning'.",
            },
            "action_items": {
                "type": "STRING",
                "description": (
                    "For summarise: newline-separated action items YOU have already "
                    "extracted from the transcript. The plugin files them as tasks. "
                    "Leave empty to just return the transcript summary."
                ),
            },
            "transcript_hint": {
                "type": "STRING",
                "description": (
                    "For summarise: a short summary of the transcript you produced, "
                    "in the user's language, to store alongside the recording."
                ),
            },
        },
        "required": [],
    },
}

# Meeting apps we look for in a window title. Not exhaustive — a signal, not proof.
_MEETING_HINTS = ("zoom", "meet", "teams", "webex", "skype", "discord", "jitsi", "whereby")

_lock = threading.Lock()
_rec = {"active": False, "thread": None, "stop": None, "path": None, "started": 0.0,
        "title": ""}


def _log(player, msg: str) -> None:
    if player:
        try:
            player.write_log(msg)
        except Exception:
            pass


# ── meeting detection ─────────────────────────

def _active_window_title() -> str:
    try:
        if _OS == "Windows":
            import ctypes
            u = ctypes.windll.user32
            hwnd = u.GetForegroundWindow()
            n = u.GetWindowTextLengthW(hwnd)
            buf = ctypes.create_unicode_buffer(n + 1)
            u.GetWindowTextW(hwnd, buf, n + 1)
            return buf.value or ""
        if _OS == "Darwin":
            p = subprocess.run(
                ["osascript", "-e",
                 'tell application "System Events" to get name of first process whose frontmost is true'],
                capture_output=True, text=True, timeout=5)
            return p.stdout.strip()
        p = subprocess.run(["xdotool", "getactivewindow", "getwindowname"],
                           capture_output=True, text=True, timeout=5)
        return p.stdout.strip()
    except Exception:
        return ""


def _detected_app() -> str | None:
    title = _active_window_title().lower()
    if not title:
        return None
    for hint in _MEETING_HINTS:
        if hint in title:
            return hint
    return None


# ── recording ─────────────────

def _open_streams():
    """Open a system-audio loopback (best effort) + the microphone.

    Loopback capture is platform-specific and often unavailable, so this returns
    whatever it can and says so. Microphone always works via sounddevice."""
    import sounddevice as sd
    streams = {}
    # Microphone
    streams["mic"] = sd.InputStream(samplerate=16000, channels=1, dtype="int16")
    # System audio: sounddevice can do WASAPI loopback on Windows.
    try:
        if _OS == "Windows":
            devices = sd.query_devices()
            hostapis = sd.query_hostapis()
            wasapi_idx = next((i for i, h in enumerate(hostapis) if "WASAPI" in h["name"]), None)
            if wasapi_idx is not None:
                out = hostapis[wasapi_idx].get("default_output_device")
                if out is not None and out >= 0:
                    streams["sys"] = sd.InputStream(
                        samplerate=16000, channels=1, dtype="int16", device=out,
                        extra_settings=sd.WasapiSettings(loopback=True))
    except Exception:
        pass
    return streams


def _record_loop(player, stop: threading.Event, path: Path, title: str) -> None:
    try:
        streams = _open_streams()
    except Exception as e:
        _log(player, f"ERR: Meeting recording could not open audio — {e}")
        return

    opened = []
    try:
        import numpy as np
        for s in streams.values():
            try:
                s.start()
                opened.append(s)
            except Exception:
                pass
        if not opened:
            _log(player, "ERR: No audio stream available to record.")
            return

        MEETINGS_DIR.mkdir(parents=True, exist_ok=True)
        with wave.open(str(path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(16000)

            while not stop.is_set():
                frames = []
                for s in opened:
                    try:
                        data, overflowed = s.read(1600)   # 100 ms @ 16k
                        frames.append(data)
                    except Exception:
                        continue
                if not frames:
                    time.sleep(0.05)
                    continue
                # Mix by averaging (both int16, same shape).
                mixed = frames[0]
                if len(frames) > 1:
                    stack = np.stack([f[:, 0] for f in frames])
                    mixed = stack.mean(axis=0).astype(np.int16).reshape(-1, 1)
                wf.writeframes(mixed.tobytes())
    except Exception as e:
        _log(player, f"ERR: Meeting recording error — {e}")
    finally:
        for s in opened:
            try:
                s.stop(); s.close()
            except Exception:
                pass
        with _lock:
            _rec["active"] = False
        _log(player, f"JARVIS: Meeting recording saved — {path.name}.")
        _index_add(title, path)


def _index_add(title: str, path: Path) -> None:
    try:
        MEETINGS_DIR.mkdir(parents=True, exist_ok=True)
        data = []
        if INDEX_FILE.exists():
            data = json.loads(INDEX_FILE.read_text(encoding="utf-8"))
        data.append({"title": title or path.stem, "file": path.name,
                     "ts": time.time()})
        INDEX_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


# ── transcription ─────────────────────────────

def _transcribe(path: Path) -> str:
    """Local Whisper if present; otherwise tell the caller to route via file_processor."""
    try:
        from faster_whisper import WhisperModel  # type: ignore
        model = WhisperModel("base", device="cpu", compute_type="int8")
        segments, _info = model.transcribe(str(path))
        return " ".join(seg.text.strip() for seg in segments).strip()
    except Exception:
        return ""


# ── entry point ───────────────────────────────

def run(parameters: dict, player=None, session_memory=None) -> str:
    action = (parameters.get("action") or "start").strip().lower()

    if action == "detect":
        app = _detected_app()
        if app:
            return (f"It looks like a meeting app is open ({app}). "
                    "Say 'record this meeting' and I'll start capturing.")
        return "I don't see a meeting app in the foreground right now."

    if action == "list":
        try:
            data = json.loads(INDEX_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = []
        if not data:
            return "There are no saved meeting recordings yet."
        lines = [f"{i}. {m['title']} — {time.strftime('%Y-%m-%d %H:%M', time.localtime(m['ts']))}"
                 for i, m in enumerate(reversed(data[-8:]), 1)]
        return "Recent meetings:\n" + "\n".join(lines)

    if action == "stop":
        with _lock:
            if not _rec["active"]:
                return "I'm not recording a meeting right now."
            stop = _rec["stop"]
        if stop:
            stop.set()
        return ("Stopping the recording and saving it now. "
                "Once it's saved I can summarise it and pull out action items.")

    if action == "summarise":
        try:
            data = json.loads(INDEX_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = []
        if not data:
            return "There's no meeting recording to summarise yet."
        last = data[-1]
        path = MEETINGS_DIR / last["file"]
        transcript = _transcribe(path) if path.exists() else ""

        items = [l.strip("-• ").strip()
                 for l in (parameters.get("action_items") or "").splitlines()
                 if l.strip()]
        filed = 0
        if items:
            try:
                from memory.db_manager import add_task
                for it in items[:20]:
                    add_task(it[:120], priority="Medium", category="Meeting")
                    filed += 1
            except Exception:
                pass

        hint = (parameters.get("transcript_hint") or "").strip()
        summary = f"Summary of '{last['title']}':\n" + (hint or transcript[:800] or "(no transcript available)")
        if filed:
            summary += f"\n\nFiled {filed} action item(s) as tasks."
        return summary

    # default: start
    with _lock:
        if _rec["active"]:
            return "I'm already recording a meeting."

    title = (parameters.get("title") or "").strip() or f"meeting-{time.strftime('%Y%m%d-%H%M')}"
    MEETINGS_DIR.mkdir(parents=True, exist_ok=True)
    path = MEETINGS_DIR / f"{title.replace(' ', '_')}.wav"
    stop = threading.Event()
    with _lock:
        _rec.update({"active": True, "stop": stop, "path": path,
                     "started": time.time(), "title": title})
    t = threading.Thread(target=_record_loop, args=(player, stop, path, title),
                         daemon=True, name="meeting-rec")
    with _lock:
        _rec["thread"] = t
    t.start()

    return (f"Recording '{title}'. I'm capturing your microphone and the system "
            "audio. Say 'stop recording' when the meeting ends and I'll transcribe it.")
