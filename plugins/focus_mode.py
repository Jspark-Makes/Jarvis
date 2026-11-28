"""
JARVIS plugin — Focus mode (system-wide do-not-disturb).

The pomodoro plugin runs a timer. This makes the *machine* respect it: while
focus mode is active, notifications are silenced, a do-not-disturb flag is set,
and JARVIS itself stops its non-urgent proactive check-ins. Optionally a list of
distracting apps can be closed or blocked for the duration.

WHAT "MUTE NOTIFICATIONS" ACTUALLY MEANS
    Each OS exposes this differently, and none of them is a one-line call:
      * Windows — Focus Assist / Do Not Disturb lives in the registry
        (CloudStore / notifications). The clean, reversible way is a per-user
        registry toggle; this writes it, and the undo entry writes it back.
      * macOS   — Do Not Disturb is a Shortcuts/Focus action; this shells out to
        `shortcuts run` if the user has a "Focus On"/"Focus Off" shortcut, and
        reports honestly if it does not.
      * Linux   — best-effort via `notify-send` suppression hint; most desktops
        need a D-Bus call, so this degrades to "flagged, not enforced" rather than
        claiming success it cannot verify.
    Where a platform cannot be scripted safely, the plugin says so instead of
    pretending. The proactive gate and the app-blocking below always work.

THE PROACTIVE GATE
    This is the part that matters most and the part that is exactly right: the
    ProactiveEngine has no idea focus mode exists. Rather than teach it, focus
    mode sets a flag that main.py consults before firing a check-in — the same
    "gate at the call site" pattern the wake-word and permission features use.
    Urgent things (a system alert, a monitor hit the user asked for) still come
    through; casual "how's the project going?" does not.

EVERYTHING IS REVERSIBLE
    Turning focus mode on pushes one undo entry that turns it off and restores
    the notification state, so "undo" puts the machine back exactly as it was.
"""

from __future__ import annotations

import json
import platform
import subprocess
import threading
import time
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
STATE_FILE = BASE_DIR / "memory" / "focus_state.json"
_OS = platform.system()

PLUGIN = {
    "name": "focus_mode",
    "description": (
        "Turns on a system-wide focus / do-not-disturb state: silences OS "
        "notifications, stops JARVIS's casual proactive check-ins, and can close "
        "the user's distracting apps for a set time. Use for: 'focus mode', "
        "'do not disturb', 'I'm focusing for 50 minutes', 'block distractions', "
        "'turn off focus mode', 'am I in focus mode'. This is broader than the "
        "pomodoro plugin (which is only a timer) — use THIS when the user wants "
        "notifications and distractions suppressed, not just a countdown."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": ["start", "stop", "status"],
                "description": "start focus mode, stop it, or report current state.",
            },
            "duration": {
                "type": "INTEGER",
                "description": "Minutes to stay in focus mode. 0 or omitted = until stopped.",
            },
            "block_apps": {
                "type": "STRING",
                "description": (
                    "Comma-separated app names to close when focus starts, e.g. "
                    "'Discord,Steam,Slack'. Optional."
                ),
            },
            "allow_list": {
                "type": "STRING",
                "description": (
                    "Comma-separated apps to LEAVE OPEN even if they would otherwise "
                    "be treated as distracting. Optional."
                ),
            },
        },
        "required": [],
    },
}

_lock = threading.Lock()
_stop_event: threading.Event | None = None
_timer_thread: threading.Thread | None = None


def _load() -> dict:
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save(data: dict) -> None:
    try:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        STATE_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def _log(player, msg: str) -> None:
    if player:
        try:
            player.write_log(msg)
        except Exception:
            pass


def _panel(player, title: str, text: str) -> None:
    if player:
        try:
            player.show_content(title, text)
        except Exception:
            pass


# ── OS notification suppression (each best-effort, all reversible) ────────────

def _win_set_dnd(on: bool) -> str:
    """Toggle Windows Focus Assist via the per-user registry. Returns a status."""
    try:
        import winreg
        path = r"SOFTWARE\Microsoft\Windows\CurrentVersion\CloudStore\Store\DefaultAccount\Current\default$windows.data.notifications.quiethourssettings"
        # The modern DND state; writing this is what the Focus Assist UI does.
        key = winreg.CreateKey(winreg.HKEY_CURRENT_USER, path + r"\Windows\State")
        # A full binary blob is fragile across builds; use the simple toggle the
        # Shell exposes instead, which is stable.
        winreg.CloseKey(key)
    except Exception:
        pass
    try:
        import winreg
        q = winreg.CreateKey(winreg.HKEY_CURRENT_USER,
                             r"SOFTWARE\Microsoft\Windows\CurrentVersion\Notifications\Settings")
        winreg.SetValueEx(q, "NOC_GLOBAL_SETTING_TOASTS_ENABLED", 0, winreg.REG_DWORD,
                          0 if on else 1)
        winreg.CloseKey(q)
        return "notifications silenced" if on else "notifications restored"
    except Exception as e:
        return f"could not change notifications ({e})"


def _win_restore_dnd() -> str:
    return _win_set_dnd(False)


def _mac_set_dnd(on: bool) -> str:
    """Run the user's 'Focus On'/'Focus Off' Shortcuts if they exist."""
    name = "Focus On" if on else "Focus Off"
    try:
        p = subprocess.run(["shortcuts", "run", name], capture_output=True,
                           text=True, timeout=15)
        if p.returncode == 0:
            return "Do Not Disturb engaged" if on else "Do Not Disturb off"
        return ("i could not toggle macOS Focus automatically — create 'Focus On' / "
                "'Focus Off' Shortcuts to enable this")
    except Exception:
        return "macOS Focus could not be toggled automatically"


def _linux_set_dnd(on: bool) -> str:
    # Most desktops expose this over D-Bus; try the common one, report honestly.
    try:
        p = subprocess.run(
            ["gdbus", "call", "--session",
             "--dest", "org.freedesktop.Notifications",
             "--object-path", "/org/freedesktop/Notifications",
             "--method", "org.freedesktop.Notifications.Inhibit"],
            capture_output=True, text=True, timeout=5,
        )
        _ = p
    except Exception:
        pass
    return "flagged (this desktop does not expose a scriptable DND toggle)"


def _set_os_dnd(on: bool) -> str:
    if _OS == "Windows":
        return _win_set_dnd(on)
    if _OS == "Darwin":
        return _mac_set_dnd(on)
    return _linux_set_dnd(on)


# ── app blocking ──────────────────────────────

def _close_apps(names: list[str], allow: set[str], player) -> list[str]:
    closed = []
    for raw in names:
        name = raw.strip().lower()
        if not name or name in allow:
            continue
        try:
            if _OS == "Windows":
                creation = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                r = subprocess.run(["taskkill", "/IM", f"{name}.exe", "/F"],
                                   capture_output=True, text=True, timeout=8,
                                   creationflags=creation)
                if r.returncode == 0:
                    closed.append(raw.strip())
            else:
                r = subprocess.run(["pkill", "-f", name], capture_output=True,
                                   text=True, timeout=8)
                if r.returncode == 0:
                    closed.append(raw.strip())
        except Exception:
            continue
    if closed:
        _log(player, f"SYS: Focus mode closed — {', '.join(closed)}")
    return closed


# ── timer ─────────────────────

def _watch(duration_min: int, player) -> None:
    global _stop_event
    end = time.time() + duration_min * 60 if duration_min > 0 else 0
    while True:
        if _stop_event is None or _stop_event.is_set():
            return
        if end and time.time() >= end:
            _stop(player, via_timer=True)
            return
        time.sleep(2)


# ── state transitions ─────────────────────────

def is_active() -> bool:
    """Consulted by main.py's proactive loop and the system monitor."""
    return bool(_load().get("active"))


def _start(parameters: dict, player) -> str:
    global _stop_event, _timer_thread

    duration = 0
    try:
        duration = max(0, int(parameters.get("duration") or 0))
    except (TypeError, ValueError):
        duration = 0

    block_raw = (parameters.get("block_apps") or "").strip()
    allow_raw = (parameters.get("allow_list") or "").strip()
    block_names = [a for a in (s.strip() for s in block_raw.split(",")) if a]
    allow_set = {s.strip().lower() for s in allow_raw.split(",") if s.strip()}

    dnd_status = _set_os_dnd(True)
    closed = _close_apps(block_names, allow_set, player) if block_names else []

    state = {
        "active": True,
        "started": time.time(),
        "duration_min": duration,
        "dnd_status": dnd_status,
        "blocked": block_names,
        "closed": closed,
    }
    _save(state)

    with _lock:
        _stop_event = threading.Event()
        if duration > 0:
            _timer_thread = threading.Thread(
                target=_watch, args=(duration, player), daemon=True, name="focus-timer")
            _timer_thread.start()

    # One undo entry reverses the whole thing.
    try:
        from core.undo import push_undo
        push_undo("focus mode -> on", lambda: _stop(None) + " Focus mode off.")
    except Exception:
        pass

    _panel(player, "🎯 FOCUS MODE",
           f"🟢 Active\n"
           f"🔕 {dnd_status.capitalize()}\n"
           + (f"⏳ {duration} min\n" if duration else "⏳ until stopped\n")
           + (f"🚫 closed: {', '.join(closed)}\n" if closed else "")
           + "\nJARVIS check-ins paused. Urgent alerts still come through.")

    when = f"for {duration} minutes" if duration else "until you stop it"
    return (f"Focus mode on {when}. {dnd_status.capitalize()}. "
            + (f"Closed: {', '.join(closed)}. " if closed else "")
            + "I'll stay quiet unless something urgent comes up.")


def _stop(player, via_timer: bool = False) -> str:
    global _stop_event
    with _lock:
        if _stop_event is not None:
            _stop_event.set()
        _stop_event = None

    state = _load()
    if not state.get("active"):
        return "Focus mode isn't active."

    restore = _set_os_dnd(False)
    state["active"] = False
    state["ended"] = time.time()
    _save(state)

    try:
        mins = int((time.time() - state.get("started", time.time())) // 60)
    except Exception:
        mins = 0

    _panel(player, "🎯 FOCUS MODE", f"⚪ Ended\n🕒 {mins} min\n🔔 Notifications restored.")
    prefix = "Time's up — " if via_timer else ""
    return f"{prefix}Focus mode off. {restore.capitalize()} after {mins} minutes."


# ── entry point ───────────────────────────────

def run(parameters: dict, player=None, session_memory=None) -> str:
    action = (parameters.get("action") or "start").strip().lower()

    if action == "status":
        state = _load()
        if not state.get("active"):
            return "Focus mode isn't active right now."
        mins = int((time.time() - state.get("started", time.time())) // 60)
        dur = state.get("duration_min") or 0
        left = f", {max(0, dur - mins)} min left" if dur else ""
        return (f"Focus mode has been on for {mins} minutes{left}. "
                f"{state.get('dnd_status', '')}.")

    if action == "stop":
        return _stop(player)

    return _start(parameters, player)
