"""Small local controls for the installed Spotify desktop app.

Spotify's public API is not configured here. This module opens Spotify search
URIs and sends Windows media-key commands; it never invents track metadata.
"""
from __future__ import annotations

import os
import re
import sys
from urllib.parse import quote


def _open(uri: str = "spotify:") -> dict:
    if sys.platform != "win32":
        return {"ok": False, "error": "Spotify desktop controls are available on Windows only."}
    try:
        os.startfile(uri)  # type: ignore[attr-defined]
        return {"ok": True, "message": "Opened Spotify."}
    except OSError as exc:
        return {"ok": False, "error": f"Could not open Spotify. Install the Spotify desktop app first: {exc}"}


def _spotify_running() -> bool:
    try:
        import psutil
        return any(p.info.get("name", "").lower() == "spotify.exe"
                   for p in psutil.process_iter(["name"]))
    except Exception:
        return False


def _media_key(key: int) -> dict:
    if sys.platform != "win32":
        return {"ok": False, "error": "Spotify desktop controls are available on Windows only."}
    if not _spotify_running():
        return {"ok": False, "error": "Spotify is not running. Open Spotify first; no media command was sent."}
    try:
        import ctypes
        user32 = ctypes.windll.user32
        user32.keybd_event(key, 0, 0, 0)
        user32.keybd_event(key, 0, 2, 0)
        return {"ok": True, "message": "Sent a Windows media-key command. Spotify playback is not directly verifiable."}
    except Exception as exc:
        return {"ok": False, "error": f"Could not send the media command: {exc}"}


def status() -> dict:
    # Spotify does not expose its current track or playback state without an
    # authenticated Spotify Web API connection. Keep the contextual widget off.
    running = _spotify_running()
    return {"ok": True, "provider": "spotify", "connected": running,
            "hasTrack": False, "playbackState": "unknown",
            "message": "Spotify desktop selected · track details and playback status are unavailable."}


def control(action: str, *, query: str = "", **_kwargs) -> dict:
    action = str(action or "").strip().lower()
    if action == "open":
        return _open()
    if action == "play" and query.strip():
        if len(query) > 160:
            return {"ok": False, "error": "Spotify search text is too long."}
        result = _open("spotify:search:" + quote(query.strip(), safe=""))
        if result.get("ok"):
            result["message"] = "Opened Spotify search. Choose a result in Spotify to start playback."
        return result
    if action in {"play", "resume"}:
        return _media_key(0xFA)  # VK_MEDIA_PLAY
    if action == "pause":
        return _media_key(0xB3)  # VK_MEDIA_PLAY_PAUSE
    if action == "next":
        return _media_key(0xB0)
    if action == "previous":
        return _media_key(0xB1)
    if action == "stop":
        return _media_key(0xB2)
    if action == "volume":
        return {"ok": False, "error": "Exact Spotify volume is unavailable without its authenticated API. Use the Windows volume control."}
    if action in {"current", "status"}:
        return status()
    return {"ok": False, "error": "Unsupported Spotify desktop action."}


def route_command(text: str) -> str | None:
    raw = " ".join(str(text or "").strip().split())
    value = raw.lower().strip(" .!?")
    if not value or not re.search(r"\b(spotify|music|song|track|playlist)\b", value):
        return None
    if re.search(r"\b(open|launch|start)\s+(spotify|the music player)\b", value):
        result = control("open")
    elif re.search(r"\b(what(?:'s| is) playing|current track|now playing)\b", value):
        return "Spotify is selected, but track details are not available in desktop-only mode."
    elif re.search(r"\bvolume\b", value):
        result = control("volume")
    elif re.search(r"\b(pause|hold)\b", value):
        result = control("pause")
    elif re.search(r"\b(stop|end)\s+(?:the\s+)?(?:music|playback|song)\b", value):
        result = control("stop")
    elif re.search(r"\b(previous|last|go back|back one)\b", value):
        result = control("previous")
    elif re.search(r"\b(skip|next)\b", value):
        result = control("next")
    elif re.search(r"\b(play|resume|continue)\b", value):
        query = re.sub(r"^(hey\s+)?(?:neo|jarvis)[, ]*", "", raw, flags=re.I)
        query = re.sub(r"\b(on|using)\s+spotify\b", "", query, flags=re.I).strip(" .!?")
        query = re.sub(r"^(play|resume|continue)(\s+music)?\s*", "", query, flags=re.I).strip()
        result = control("play", query=query) if query else control("play")
    else:
        return None
    return str(result.get("message") or result.get("error") or "Spotify did not confirm the request.")
