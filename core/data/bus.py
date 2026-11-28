"Thread-safe pub/sub bus for live command-center data."""
from __future__ import annotations
import logging
import threading
from collections import defaultdict
from typing import Any, Callable
log = logging.getLogger(__name__)
Subscriber = Callable[[Any], None]

class DataBus:
    def __init__(self) -> None:
        self._subs: dict[str, list[Subscriber]] = defaultdict(list)
        self._latest: dict[str, Any] = {}
        self._lock = threading.RLock()

    def subscribe(self, topic: str, callback: Subscriber) -> None:
        with self._lock:
            if callback not in self._subs[topic]:
                self._subs[topic].append(callback)
            latest = self._latest.get(topic)
        if latest is not None:
            try:
                callback(latest)
            except Exception:
                log.exception("Live subscriber replay failed: %s", topic)

    def unsubscribe(self, topic: str, callback: Subscriber) -> None:
        with self._lock:
            if callback in self._subs[topic]:
                self._subs[topic].remove(callback)

    def publish(self, topic: str, payload: Any) -> None:
        with self._lock:
            self._latest[topic] = payload
            subscribers = list(self._subs[topic])
        for callback in subscribers:
            try:
                callback(payload)
            except Exception:
                log.exception("Live subscriber failed: %s", topic)

    def latest(self, topic: str, default: Any = None) -> Any:
        with self._lock:
            return self._latest.get(topic, default)

bus = DataBus()
