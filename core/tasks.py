# -*- coding: utf-8 -*-
"""
core/tasks.py — background task runner so JARVIS can multitask.

WHY
    Today every tool runs inside the Live session's turn: while a long job
    (disk scan, download, big search) runs, JARVIS can't answer anything else.
    This module runs work OUTSIDE the turn, in worker threads, and notifies
    the user when it finishes — by speech (queued and spoken at the next
    opportunity) and by HUD notification.

DESIGN
    * run_task(name, fn, ...) — spawn work on a thread, register it, and
      return immediately with a task id. The Live session stays free.
    * On completion: listeners fire (HUD toast + log), and a spoken
      notification is queued for the live loop to deliver.
    * list_tasks()/status_text() — the model and the panel can report.
    * cancel(id) — cooperative: sets an event the fn can poll.

STORAGE
    Nothing persisted; a task is process-local state.
"""

from __future__ import annotations

import threading
import time
import traceback
import uuid
from collections import deque

_lock = threading.RLock()
_tasks: dict = {}
_order: deque = deque(maxlen=50)
_speech_queue: deque = deque(maxlen=20)
_listeners: list = []
_max_concurrent = 6


def _default_estimate(name: str) -> int:
    label = str(name).lower()
    if "disk" in label:
        return 120
    if "network" in label or "net_" in label or "net " in label:
        return 60
    if "image" in label:
        return 90
    if "video" in label:
        return 60
    if "agent" in label or "plan" in label:
        return 120
    if "search" in label or "research" in label or "file" in label:
        return 45
    return 30


def format_duration(seconds: int | float) -> str:
    """Format an estimated or elapsed duration compactly for voice and HUD."""
    total_minutes = max(0, int((float(seconds) + 59) // 60))
    if total_minutes < 1:
        return "under 1 min"
    hours, minutes = divmod(total_minutes, 60)
    if hours and minutes:
        return f"{hours}h {minutes}m"
    if hours:
        return f"{hours}h"
    return f"{minutes} min"


# ---------------------------------------------------------------------------
# notifications
# ---------------------------------------------------------------------------

def add_listener(cb) -> None:
    """cb(task_id, state, summary_text) — called on a worker thread at finish."""
    with _lock:
        if cb not in _listeners:
            _listeners.append(cb)


def _notify(task_id: str, state: str, summary: str) -> None:
    with _lock:
        listeners = tuple(_listeners)
    for cb in listeners:
        try:
            cb(task_id, state, summary)
        except Exception as e:
            print(f"[Tasks] listener error: {e}")


def _speak(text: str) -> None:
    """Queue a line for JARVIS to say at the next opportunity."""
    with _lock:
        _speech_queue.append({"text": str(text), "ts": time.time()})


def pop_speech() -> str:
    """Pop the oldest queued speech line, or ''. Called by the live loop."""
    with _lock:
        if _speech_queue:
            return _speech_queue.popleft()["text"]
    return ""


def pending_speech() -> int:
    with _lock:
        return len(_speech_queue)


# ---------------------------------------------------------------------------
# task registry
# ---------------------------------------------------------------------------

def run_task(name: str, fn, *, summary: str = "",
             speak_on_done: bool = True, notify: bool = True,
             estimated_seconds: int | float | None = None) -> str:
    """Run fn(cancel_event) in a worker thread; return a task id immediately.

    name — human label ("Disk scan"); fn receives a threading.Event to poll
    for cancellation and returns a short result string.
    estimated_seconds — approximate duration shown with a live remaining-time
    estimate. The estimate is informational and never delays task completion.
    """
    if estimated_seconds is None:
        estimate = _default_estimate(name)
    else:
        try:
            estimate = int(estimated_seconds)
        except (TypeError, ValueError):
            raise ValueError("Task estimate must be a positive number of seconds.") from None
        if estimate < 1 or estimate > 86_400 * 70:
            raise ValueError("Task estimate must be between 1 second and 70 days.")
    tid = uuid.uuid4().hex[:8]
    cancel_evt = threading.Event()

    def _runner():
        t0 = time.time()
        with _lock:
            task = _tasks.get(tid)
            if task is None:
                return
            task["state"] = "running"
        failed = False
        try:
            result = fn(cancel_evt)
            text = str(result) if result is not None else "done"
        except Exception as e:
            failed = True
            traceback.print_exc()
            text = f"failed: {e}"
            try:
                from core.selfcheck.monitor import capture_exception
                capture_exception(e, component=f"task.{name}",
                                  message="Background task failed")
            except Exception:
                pass
        dur = round(time.time() - t0, 1)
        with _lock:
            task = _tasks.get(tid)
            # reset() removes active records; a late worker must not recreate
            # them or emit stale completion notifications.
            if task is None:
                return
            state = "failed" if failed else "done"
            task["state"] = state
            task["result"] = text
            task["duration"] = dur
            task["finished"] = time.time()
            evicted = _order[0] if len(_order) == _order.maxlen else None
            _order.append(tid)
            if evicted is not None:
                old_task = _tasks.get(evicted)
                if old_task and old_task["state"] in ("done", "failed"):
                    _tasks.pop(evicted, None)
        if notify:
            _notify(tid, state, text)
        if speak_on_done:
            _speak(f"{name} finished. {text[:160]}" if not failed
                   else f"{name} failed. {text[:160]}")

    task = {
        "id": tid, "name": name, "state": "queued", "result": "",
        "summary": summary or name, "started": time.time(), "duration": 0,
        "estimated_seconds": estimate, "finished": None,
        "cancel": cancel_evt,
    }
    with _lock:
        running = sum(1 for t in _tasks.values() if t["state"] in ("queued", "running"))
        if running >= _max_concurrent:
            return ""   # too many concurrent tasks; caller reports
        _tasks[tid] = task
    worker = threading.Thread(target=_runner, daemon=True, name=f"task-{tid}")
    try:
        worker.start()
    except Exception:
        with _lock:
            _tasks.pop(tid, None)
        raise
    return tid


def cancel(task_id: str) -> bool:
    with _lock:
        t = _tasks.get(task_id)
        if t and t["state"] in ("queued", "running"):
            t["cancel"].set()
            return True
    return False


def list_tasks() -> list[dict]:
    now = time.time()
    with _lock:
        completion_order = {tid: index for index, tid in enumerate(_order)}
        items = []
        for tid, t in _tasks.items():
            if t["state"] in ("queued", "running") or tid in _order:
                item = {k: v for k, v in t.items() if k != "cancel"}
                elapsed = max(0, int(now - (t.get("started") or now)))
                item["elapsed_seconds"] = elapsed
                if t["state"] in ("queued", "running"):
                    item["remaining_seconds"] = max(0, t["estimated_seconds"] - elapsed)
                    item["eta_timestamp"] = t["started"] + t["estimated_seconds"]
                else:
                    item["remaining_seconds"] = 0
                    item["eta_timestamp"] = None
                items.append(item)
        items.sort(key=lambda t: (
            0 if t["state"] in ("queued", "running") else 1,
            -(t.get("started") or 0) if t["state"] in ("queued", "running")
            else -completion_order[t["id"]],
        ))
        return items


def active_count() -> int:
    with _lock:
        return sum(1 for t in _tasks.values() if t["state"] in ("queued", "running"))


def status_text() -> str:
    with _lock:
        running = [t for t in _tasks.values() if t["state"] in ("queued", "running")]
        if not running:
            recent = [t for t in _tasks.values() if t["state"] in ("done", "failed")][-3:]
            if recent:
                return ("No tasks running. Recently finished: "
                        + "; ".join(
                            f"{t['name']} ({format_duration(t['duration'])}, "
                            f"estimated {format_duration(t['estimated_seconds'])})"
                            for t in recent
                        ) + ".")
            return "No tasks running."
        now = time.time()
        return ("Working on " + ", ".join(
            f"{t['name']} (estimated {format_duration(t['estimated_seconds'])}, "
            f"{format_duration(max(0, t['estimated_seconds'] - int(now - t['started'])))} left)"
            for t in running
        ) + f" ({len(running)} task(s)).")


def reset() -> None:
    with _lock:
        for task in _tasks.values():
            if task["state"] in ("queued", "running"):
                task["cancel"].set()
        _tasks.clear()
        _order.clear()
        _speech_queue.clear()
        _listeners.clear()


if __name__ == "__main__":
    def job(evt):
        evt.wait(1)
        return "slept one second"
    tid = run_task("Sleep test", job, summary="demo")
    time.sleep(1.5)
    print(status_text())
    print("speech:", pop_speech())
    print("tasks:", list_tasks())
