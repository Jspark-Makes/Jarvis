"""
focus_timer — a single self-contained Pomodoro timer.

No scheduler, no cron, no thread pool: one daemon thread sleeps in 1-second
ticks and prints the result when it lands. Pausing is a flag the tick loop
checks, so pause/resume/cancel are all trivial and none of them can leave a
half-started OS timer behind.

Only one timer runs at a time; starting a new one supersedes the old.
"""
from __future__ import annotations

import threading
import time

_state = {
    "thread": None,
    "cancel": False,
    "paused": False,
    "remaining": 0.0,
    "label": "",
}
_lock = threading.Lock()


def _run(total: float, label: str) -> None:
    started = time.monotonic()
    while True:
        time.sleep(1.0)
        with _lock:
            if _state["cancel"]:
                return
            if _state["paused"]:
                # While paused, the effective start keeps sliding so the
                # countdown does not burn down in the background.
                started += 1.0
                continue
            elapsed = time.monotonic() - started
            _state["remaining"] = max(0.0, total - elapsed)
            if elapsed >= total:
                _state["remaining"] = 0.0
                break
    print(f"[Focus] ⏱️  '{label or 'focus'}' timer finished.")


def _fmt(seconds: float) -> str:
    m, s = divmod(int(seconds), 60)
    return f"{m}m {s:02d}s" if m else f"{s}s"


def focus_timer(parameters: dict, player=None, **_kw) -> str:
    action = (parameters.get("action") or "start").lower().strip()
    with _lock:
        if action == "start":
            try:
                minutes = float(parameters.get("minutes", 25.0) or 25.0)
            except (TypeError, ValueError):
                minutes = 25.0
            minutes = max(0.1, min(minutes, 180.0))
            label = (parameters.get("label") or "").strip()
            _state["cancel"] = False
            _state["paused"] = False
            _state["remaining"] = minutes * 60.0
            _state["label"] = label
            t = threading.Thread(target=_run, args=(minutes * 60.0, label),
                                 daemon=True, name="focus-timer")
            _state["thread"] = t
            t.start()
            return (f"Focus timer running for {minutes:g} minutes"
                    + (f" — {label}" if label else "") + ".")
        if action == "pause":
            _state["paused"] = True
            return "Focus timer paused."
        if action == "resume":
            _state["paused"] = False
            return "Focus timer resumed."
        if action == "status":
            if not _state["thread"] or not _state["thread"].is_alive():
                return "No focus timer is running."
            rem = _fmt(_state["remaining"])
            return (f"Focus timer has {rem} left"
                    + (" (paused)." if _state["paused"] else "."))
        if action == "cancel":
            _state["cancel"] = True
            return "Focus timer cancelled."
    return "Use action = start | pause | resume | status | cancel."
