"""Authenticated localhost client for the independent VYNEX music player.

Playback itself always remains in VYNEX. This module only sends validated
commands and consumes confirmed status/events from its local integration API.
"""
from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable

_DEFAULT_URL = "http://127.0.0.1:47831/v1"
_ACTIONS = {"play", "pause", "toggle", "stop", "next", "previous", "volume", "track", "playlist", "liked", "seek"}


def selected_player() -> str:
    try:
        from memory.config_manager import load_api_keys
        return "spotify" if str(load_api_keys().get("music_player") or "vynex").lower() == "spotify" else "vynex"
    except Exception:
        return "vynex"


def _config() -> tuple[str, str, str]:
    try:
        from memory.config_manager import load_api_keys
        cfg = load_api_keys()
    except Exception:
        cfg = {}
    base = str(cfg.get("vynex_base_url") or _DEFAULT_URL).strip().rstrip("/")
    try:
        from core import secrets
        token = secrets.get("vynex_api_token")
    except Exception:
        token = ""
    executable = str(cfg.get("vynex_executable") or "").strip()
    parsed = urllib.parse.urlsplit(base)
    if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
        base = _DEFAULT_URL
    return base, token, executable


def _request(path: str, *, method: str = "GET", body: dict | None = None,
             timeout: float = 3.0, binary: bool = False):
    base, token, _ = _config()
    if not token:
        return {"ok": False, "connected": False,
                "error": "VYNEX is not paired yet. Copy its local integration token from VYNEX Settings and add it in JARVIS Music settings."}
    data = json.dumps(body or {}, ensure_ascii=False).encode("utf-8") if body is not None else None
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = response.read(1024 * 1024 + 1)
            if len(payload) > 1024 * 1024:
                return {"ok": False, "error": "VYNEX response exceeded the 1 MB limit."}
            if binary:
                import base64
                mime = response.headers.get_content_type() or "image/jpeg"
                return {"ok": True, "data_url": f"data:{mime};base64,{base64.b64encode(payload).decode('ascii')}"}
            result = json.loads(payload.decode("utf-8")) if payload else {}
            return result if isinstance(result, dict) else {"ok": False, "error": "Invalid VYNEX response."}
    except urllib.error.HTTPError as exc:
        detail = exc.read(2048).decode("utf-8", "replace")
        return {"ok": False, "connected": exc.code != 401,
                "error": f"VYNEX returned HTTP {exc.code}: {detail[:300]}"}
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        return {"ok": False, "connected": False,
                "error": f"VYNEX is unavailable: {getattr(exc, 'reason', str(exc))}"}


def status() -> dict:
    result = _request("/status")
    result.setdefault("connected", bool(result.get("ok")))
    return result


def ensure_available(timeout: float = 20.0) -> dict:
    """Start the configured packaged VYNEX app and wait for its authenticated API."""
    current = status()
    if current.get("connected"):
        return current
    _base, token, _executable = _config()
    if not token:
        return current
    launched = open_vynex()
    if not launched.get("ok"):
        return {**current, "ok": False, "error": launched.get("error") or current.get("error")}
    deadline = time.monotonic() + max(1.0, min(float(timeout), 30.0))
    last = current
    while time.monotonic() < deadline:
        time.sleep(0.6)
        last = status()
        if last.get("connected"):
            return last
    return {**last, "ok": False,
            "error": "I opened VYNEX but its integration service did not come online. If an older VYNEX window is already open, close it once so the updated packaged player can start."}


def search(query: str) -> dict:
    query = str(query or "").strip()[:160]
    if not query:
        return {"ok": False, "error": "Enter a song, artist or album to search."}
    return _request("/search?" + urllib.parse.urlencode({"q": query}))


def playlists() -> dict:
    return _request("/playlists")


def artwork(cover_id: str) -> dict:
    cover_id = str(cover_id or "")
    if not re.fullmatch(r"[a-fA-F0-9]{20}\.(?:jpg|png|webp)", cover_id):
        return {"ok": False, "error": "Invalid artwork id."}
    return _request("/artwork/" + urllib.parse.quote(cover_id), binary=True)


def control(action: str, *, query: str = "", playlist_id: str = "",
            volume: float | None = None, track_id: str = "",
            position: float | None = None) -> dict:
    action = str(action or "").strip().lower()
    if action not in _ACTIONS:
        return {"ok": False, "error": "Unsupported VYNEX action."}
    body: dict = {"action": action}
    if query:
        body["query"] = str(query).strip()[:160]
    if playlist_id:
        body["playlistId"] = str(playlist_id)[:100]
    if track_id:
        body["trackId"] = str(track_id)[:200]
    if position is not None:
        try:
            position = float(position)
        except (TypeError, ValueError):
            return {"ok": False, "error": "Position must be zero or greater."}
        if position < 0:
            return {"ok": False, "error": "Position must be zero or greater."}
        body["position"] = position
    if volume is not None:
        try:
            value = float(volume)
        except (TypeError, ValueError):
            return {"ok": False, "error": "Volume must be between 0 and 100."}
        if not 0 <= value <= 100:
            return {"ok": False, "error": "Volume must be between 0 and 100."}
        body["volume"] = value / 100.0
    return _request("/control", method="POST", body=body, timeout=8.0)


def open_vynex() -> dict:
    _base, _token, executable = _config()
    candidates = [executable] if executable else []
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            try:
                if os.name == "nt":
                    os.startfile(candidate)  # type: ignore[attr-defined]
                else:
                    subprocess.Popen([candidate], close_fds=True)
                return {"ok": True, "message": "VYNEX launch requested."}
            except Exception as exc:
                if getattr(exc, "winerror", None) == 4551:
                    return {"ok": False,
                            "error": "Windows Application Control blocked VYNEX. Ask your device administrator to allow a trusted, signed VYNEX build; JARVIS cannot bypass this policy."}
                return {"ok": False, "error": f"Could not open VYNEX: {exc}"}
    return {"ok": False,
            "error": "Set the VYNEX application path in JARVIS Music settings, then try again."}


def handle_command(action: str, query: str = "", volume: float | None = None) -> str:
    action = str(action or "").lower()
    if action == "open":
        result = open_vynex()
        return result.get("message") or result.get("error", "VYNEX could not be opened.")
    if action == "current":
        result = status()
        track = result.get("track") or {}
        if not result.get("connected"):
            return result.get("error", "VYNEX is unavailable.")
        if not track.get("id"):
            return "VYNEX is connected, but no track is loaded."
        state = "playing" if result.get("isPlaying") else "paused"
        return f"VYNEX confirms {state}: {track.get('title', 'Unknown track')} by {track.get('artist', 'Unknown artist')}."
    if action in {"play", "playlist", "liked"}:
        available = ensure_available()
        if not available.get("connected"):
            return available.get("error", "VYNEX could not be connected.")
    if action == "play" and query:
        result = control("play", query=query)
    elif action == "play" and not (available.get("hasTrack") or (available.get("track") or {}).get("id")):
        # A plain "play music" request starts the user's existing liked queue
        # when nothing is loaded; a paused/current track still resumes normally.
        result = control("liked")
    elif action == "playlist":
        result = control("playlist", query=query or "liked")
    else:
        result = control(action, volume=volume)
    if not result.get("ok"):
        return result.get("error", "VYNEX did not confirm that command.")
    confirmed = result.get("status") or {}
    track = confirmed.get("track") or {}
    if action in {"play", "track", "playlist", "liked"}:
        if track.get("id") and confirmed.get("isPlaying"):
            return f"VYNEX is playing {track.get('title', 'the selected track')} by {track.get('artist', 'Unknown artist')}."
        return result.get("message", "VYNEX accepted the request; playback status is still being confirmed.")
    if action == "pause":
        if track.get("id") and not confirmed.get("isPlaying"):
            return "VYNEX confirms playback is paused."
        return "VYNEX received the pause request, but has not confirmed a loaded paused track yet."
    if action == "stop":
        if not track.get("id") and confirmed.get("connected"):
            return "VYNEX confirms playback is stopped and no track is loaded."
        return "VYNEX received the stop request, but has not confirmed the stopped state yet."
    if action == "next":
        if track.get("id"):
            return f"VYNEX is on {track.get('title', 'the next track')} by {track.get('artist', 'Unknown artist')}."
        return "VYNEX received the skip request, but has not confirmed another track."
    if action == "previous":
        if track.get("id"):
            return f"VYNEX is on {track.get('title', 'the previous track')} by {track.get('artist', 'Unknown artist')}."
        return "VYNEX received the previous-track request, but has not confirmed a track."
    if action == "volume":
        return f"VYNEX volume set to {round(float(volume or 0))} percent."
    return result.get("message", "VYNEX confirmed the command.")


def dispatch_tool(args: dict) -> str:
    if selected_player() == "spotify":
        from core.features import spotify
        result = spotify.control(str((args or {}).get("action") or "status"),
                                 query=str((args or {}).get("query") or ""))
        return str(result.get("message") or result.get("error") or "Spotify did not confirm the request.")
    action = str(args.get("action") or "").strip().lower()
    query = str(args.get("query") or "").strip()[:160]
    if action == "resume":
        action = "play"
    if action == "volume":
        value = args.get("volume_percent")
        try:
            value = int(value)
        except (TypeError, ValueError):
            return "Choose a volume from 0 to 100 percent."
        if not 0 <= value <= 100:
            return "Choose a volume from 0 to 100 percent."
        return handle_command("volume", volume=value)
    if action == "playlist":
        return handle_command("playlist", query=query or "liked")
    return handle_command(action, query=query)


class VynexEventMonitor:
    """WebSocket event consumer with bounded reconnect and truthful offline state."""

    def __init__(self, on_update: Callable[[dict], None]) -> None:
        self._on_update = on_update
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="vynex-events")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread and thread is not threading.current_thread():
            thread.join(timeout=1.5)
        self._thread = None

    def _publish(self, value: dict) -> None:
        try:
            self._on_update(value)
        except Exception:
            pass

    def _run(self) -> None:
        delay = 1.0
        while not self._stop.is_set():
            base, token, _ = _config()
            if not token:
                value = {"connected": False, "hasTrack": False, "error": "VYNEX is not paired."}
                if value != self._last:
                    self._last = value
                    self._publish(value)
                self._stop.wait(2)
                continue
            try:
                from websockets.sync.client import connect
                parsed = urllib.parse.urlsplit(base)
                uri = urllib.parse.urlunsplit(("ws", parsed.netloc, parsed.path + "/events", "", ""))
                with connect(uri, additional_headers={"Authorization": f"Bearer {token}"},
                             open_timeout=2, close_timeout=1, ping_interval=15,
                             max_size=1024 * 1024) as websocket:
                    delay = 1.0
                    snapshot = status()
                    if snapshot.get("ok"):
                        snapshot["event"] = "playback_connected"
                        self._last = snapshot
                        self._publish(snapshot)
                    while not self._stop.is_set():
                        try:
                            message = websocket.recv(timeout=1)
                        except TimeoutError:
                            continue
                        value = json.loads(message)
                        if isinstance(value, dict):
                            value.setdefault("connected", True)
                            self._last = value
                            self._publish(value)
            except Exception as exc:
                value = {"event": "playback_disconnected", "connected": False,
                         "hasTrack": False, "error": str(exc)[:220]}
                if value != self._last:
                    self._last = value
                    self._publish(value)
                    try:
                        from core.selfcheck.monitor import record_error
                        record_error(value["error"], component="vynex.websocket",
                                     category="integration", severity="medium")
                    except Exception:
                        pass
                self._stop.wait(delay)
                delay = min(15.0, delay * 1.7)


_monitor_lock = threading.Lock()
_monitor: VynexEventMonitor | None = None


def start_monitor(on_update: Callable[[dict], None]) -> None:
    global _monitor
    with _monitor_lock:
        if _monitor is None:
            _monitor = VynexEventMonitor(on_update)
        _monitor.start()


def update_monitor(on_update: Callable[[dict], None]) -> None:
    """Replace the UI event sink on a live monitor without reconnecting it."""
    global _monitor
    with _monitor_lock:
        if _monitor is None:
            _monitor = VynexEventMonitor(on_update)
        else:
            _monitor._on_update = on_update
        _monitor.start()


def stop_monitor() -> None:
    with _monitor_lock:
        if _monitor is not None:
            _monitor.stop()


def route_command(text: str) -> str | None:
    """Small, deterministic natural-language music command grammar."""
    if selected_player() == "spotify":
        from core.features import spotify
        return spotify.route_command(text)
    raw = " ".join(str(text or "").strip().split())
    t = raw.lower().strip(" .!?")
    if not t:
        return None
    if re.search(r"\b(open|launch|start)\s+(vynex|the music player)\b", t):
        return handle_command("open")
    if not any(word in t for word in ("vynex", "music", "song", "track", "playlist")):
        return None
    if re.search(r"\b(what(?:'s| is) playing|current track|now playing)\b", t):
        return handle_command("current")
    volume_match = re.search(r"\b(?:volume|sound)\s+(?:to\s+)?(\d{1,3})\s*(?:percent|%)?\b", t)
    if volume_match:
        return handle_command("volume", volume=int(volume_match.group(1)))
    if re.search(r"\b(pause|hold)\b", t):
        return handle_command("pause")
    if re.search(r"\b(stop|end)\s+(?:the\s+)?(?:music|playback|song)\b", t):
        return handle_command("stop")
    if re.search(r"\b(previous|last|go back|back one)\b", t):
        return handle_command("previous")
    if re.search(r"\b(skip|next)\b", t):
        return handle_command("next")
    if re.search(r"\b(play|resume|continue)\b", t):
        if re.search(r"\b(favou?rite|liked|my)\b.*\bplaylist\b", t) or "playlist" in t:
            query = "liked" if re.search(r"\b(favou?rite|liked|my)\b", t) else " ".join(
                raw.split("playlist", 1)[-1].strip(" :'").split())
            return handle_command("playlist", query=query)
        query = re.sub(r"^(hey\s+)?jarvis[, ]*", "", raw, flags=re.I)
        query = re.sub(r"\b(on|using)\s+vynex\b", "", query, flags=re.I).strip(" .!?")
        query = re.sub(r"^(play|resume|continue)(\s+music)?\s*", "", query, flags=re.I).strip()
        return handle_command("play", query=query)
    return None
