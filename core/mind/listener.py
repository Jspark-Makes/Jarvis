# PILLAR 1 - continuous observation of the world, not just commands.
from __future__ import annotations
import logging
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

log = logging.getLogger(__name__)

@dataclass
class Signal:
    source: str
    kind: str
    content: str
    priority: int
    ts: float = field(default_factory=time.time)
    meta: dict = field(default_factory=dict)

class Listener:
    def __init__(self) -> None:
        self._callbacks: list[Callable[[Signal], None]] = []
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._last: dict = {}
        self._running = False

    def on_signal(self, cb: Callable[[Signal], None]) -> None:
        if cb not in self._callbacks:
            self._callbacks.append(cb)

    def _emit(self, sig: Signal) -> None:
        for cb in list(self._callbacks):
            try:
                cb(sig)
            except Exception:
                log.exception("Listener callback failed")

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._stop.clear()
        watchers = [
            ("clipboard", self._watch_clipboard, 3.0),
            ("calendar", self._watch_calendar, 60.0),
            ("downloads", self._watch_downloads, 15.0),
            ("battery", self._watch_battery, 30.0),
        ]
        for name, fn, interval in watchers:
            thread = threading.Thread(target=self._loop, args=(name, fn, interval),
                                      name=f"listener-{name}", daemon=True)
            thread.start()
            self._threads.append(thread)

    def stop(self) -> None:
        self._stop.set()
        self._running = False
        for thread in self._threads:
            thread.join(timeout=2)
        self._threads = []

    def _loop(self, name: str, fn, interval: float) -> None:
        while not self._stop.wait(interval):
            try:
                fn()
            except Exception:
                log.debug("Watcher %s failed", name, exc_info=True)

    # ---------- watchers ----------
    def _watch_clipboard(self) -> None:
        try:
            import pyperclip
        except Exception:
            return
        try:
            content = (pyperclip.paste() or "").strip()
        except Exception:
            return
        if not content:
            return
        fingerprint = content[:200]
        if fingerprint != self._last.get("clipboard"):
            self._last["clipboard"] = fingerprint
            self._emit(Signal("clipboard", "change", content[:200], 2))

    def _watch_calendar(self) -> None:
        try:
            from core.data import workspace
            events = workspace.list_events(days_ahead=1) or []
        except Exception:
            return
        now = time.time()
        for event in events:
            start = event.get("start_ts") or event.get("event_time")
            if not isinstance(start, (int, float)):
                continue
            starts_in = start - now
            key = f"cal_{event.get('id', event.get('title', '?'))}"
            if 240 < starts_in < 300 and key not in self._last:
                self._last[key] = True
                self._emit(Signal("calendar", "event",
                                  f"'{event.get('title', 'event')}' starts in 5 minutes",
                                  8, meta={"event_id": event.get("id")}))

    def _watch_downloads(self) -> None:
        directory = Path.home() / "Downloads"
        if not directory.exists():
            return
        try:
            newest = max(directory.iterdir(), key=lambda p: p.stat().st_mtime, default=None)
        except Exception:
            return
        if newest is None:
            return
        try:
            stamp = newest.stat().st_mtime
        except Exception:
            return
        key = f"file_{newest.name}_{int(stamp)}"
        if key in self._last:
            return
        self._last[key] = True
        if time.time() - stamp < 90:
            self._emit(Signal("file", "event", f"New file in Downloads: {newest.name}",
                              3, meta={"path": str(newest)}))

    def _watch_battery(self) -> None:
        try:
            import psutil
            battery = psutil.sensors_battery()
        except Exception:
            return
        if not battery:
            return
        if battery.percent < 20 and not battery.power_plugged:
            if "battery_low" not in self._last:
                self._last["battery_low"] = True
                self._emit(Signal("system", "alert",
                                  f"Battery at {battery.percent:.0f}%, not plugged in", 7))
        elif battery.percent > 30:
            self._last.pop("battery_low", None)

listener = Listener()
