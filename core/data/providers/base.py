"Base class for non-blocking live data providers."""
from __future__ import annotations
import logging
import threading
from abc import ABC, abstractmethod
from core.data.bus import DataBus, bus as global_bus
class BaseProvider(ABC):
    topic = "provider.unnamed"
    interval_sec = 5.0
    def __init__(self, bus: DataBus | None = None) -> None:
        # Fall back to the shared bus when a caller passes None explicitly.
        # A subclass written as `def __init__(self, bus=None): super().__init__(bus)`
        # overrides the default argument, so self.bus became None and every tick
        # died on `None.publish`. Guarding here fixes that shape once instead of
        # at each call site.
        self.bus = bus if bus is not None else global_bus
        self.log = logging.getLogger(f"provider.{self.topic}")
        self._bus_warned = False
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
    def start(self) -> None:
        if self._thread and self._thread.is_alive(): return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name=f"prov-{self.topic}", daemon=True)
        self._thread.start()
    def stop(self) -> None:
        self._stop.set()
        if self._thread: self._thread.join(timeout=3)
    def _run(self) -> None:
        self._safe_tick()
        while not self._stop.wait(self.interval_sec): self._safe_tick()
    def _safe_tick(self) -> None:
        # A provider must never take the process down, and must never busy-loop
        # on the same exception. If the bus is missing the tick is skipped and
        # reported once, rather than raising every interval forever.
        if self.bus is None:
            if not self._bus_warned:
                self._bus_warned = True
                self.log.error("Provider %s has no bus; ticks are being skipped.", self.topic)
            return
        try:
            payload = self.fetch()
            if payload is not None:
                self.bus.publish(self.topic, payload)
        except Exception:
            self.log.exception("Provider tick failed")
    @abstractmethod
    def fetch(self): ...
