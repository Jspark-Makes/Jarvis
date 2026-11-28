# -*- coding: utf-8 -*-
"""
core/net_sniff.py — packet capture into a ring buffer.

THE ONE RULE: payload bytes are NEVER captured, stored, or logged. Every
packet is reduced to (time, src, dst, sport, dport, proto, size) in the
handler and the payload is dropped. A network radar must not become a
keylogger-by-accident.

Scapy is optional; without it the sniffer cannot capture and callers must
report that honestly (the HUD shows "capture unavailable" instead of a
pretend-empty capture).
"""

from __future__ import annotations

import collections
import threading
import time
from dataclasses import dataclass


@dataclass
class Pkt:
    t: float
    src: str
    dst: str
    sport: int
    dport: int
    proto: str            # TCP | UDP | ICMP | ARP | OTHER
    size: int


class Sniffer:
    """Threaded capture with a fixed-size ring buffer (default: last 30 s)."""

    def __init__(self, window_s: float = 30.0, maxlen: int = 5000):
        self.window = window_s
        self.buf: collections.deque = collections.deque(maxlen=maxlen)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.iface: str | None = None
        self.bpf: str = ""
        self.running = False
        self.started_at = 0.0
        self.captured = 0
        self.error = ""

    def start(self, iface: str | None = None, bpf: str = "") -> tuple[bool, str]:
        if self.running:
            return True, "already running"
        try:
            import scapy.all  # noqa: F401 — probe import; raises if absent
        except Exception as e:
            self.error = f"capture unavailable (scapy/Npcap missing: {e})"
            return False, self.error
        self.iface = iface or None
        self.bpf = bpf or ""
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="net-sniff")
        self._thread.start()
        self.running = True
        self.started_at = time.time()
        return True, "started"

    def stop(self):
        self._stop.set()
        self.running = False
        if self._thread:
            self._thread.join(timeout=2)
            self._thread = None

    def snapshot(self) -> list:
        cutoff = time.time() - self.window
        with_dummy = list(self.buf)
        return [p for p in with_dummy if p.t >= cutoff]

    def stats(self) -> dict:
        return {"running": self.running, "captured": self.captured,
                "window_s": self.window, "bpf": self.bpf,
                "started_at": self.started_at, "error": self.error}

    def _run(self):
        from scapy.all import sniff, TCP, UDP, ICMP, ARP  # type: ignore

        def _handle(p):
            try:
                if ARP in p:
                    proto, sp, dp = "ARP", 0, 0
                    src = getattr(p[ARP], "psrc", "")
                    dst = getattr(p[ARP], "pdst", "")
                elif TCP in p:
                    proto, sp, dp = "TCP", int(p[TCP].sport), int(p[TCP].dport)
                    src = getattr(p, "src", "") or ""
                    dst = getattr(p, "dst", "") or ""
                elif UDP in p:
                    proto, sp, dp = "UDP", int(p[UDP].sport), int(p[UDP].dport)
                    src = getattr(p, "src", "") or ""
                    dst = getattr(p, "dst", "") or ""
                elif ICMP in p:
                    proto, sp, dp = "ICMP", 0, 0
                    src = getattr(p, "src", "") or ""
                    dst = getattr(p, "dst", "") or ""
                else:
                    proto, sp, dp = "OTHER", 0, 0
                    src = getattr(p, "src", "") or ""
                    dst = getattr(p, "dst", "") or ""
                # Payload is never read — only the header fields above.
                self.buf.append(Pkt(time.time(), src, dst, sp, dp, proto, len(p)))
                self.captured += 1
            except Exception:
                pass

        try:
            sniff(iface=self.iface, filter=self.bpf or None, prn=_handle,
                  store=False, stop_filter=lambda _: self._stop.is_set())
        except Exception as e:
            self.error = str(e)
        finally:
            self.running = False


if __name__ == "__main__":
    s = Sniffer(window_s=10)
    ok, msg = s.start(bpf="icmp")
    print("start:", ok, msg)
    time.sleep(3)
    print("captured:", len(s.snapshot()), "stats:", s.stats())
    s.stop()
