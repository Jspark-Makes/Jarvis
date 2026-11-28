# -*- coding: utf-8 -*-
"""
core/net_state.py — the shared in-memory model for the Network Radar.

One singleton that the panel, the bridge and the tool all read from. Holds the
discovered host table, the optional sniffer, and simple firewall state.
Nothing here is persisted to disk.
"""

from __future__ import annotations

import threading
import time
from collections import deque

from core import net_probe

_lock = threading.RLock()
_hosts: dict = {}          # ip -> Host
_history: deque = deque(maxlen=600)   # (timestamp, packets-per-second)
_sniffer = None            # lazily created
_firewall = {"mode": "standard", "on": None, "blocked": 0}
_last_scan = 0.0


def sniffer():
    global _sniffer
    with _lock:
        if _sniffer is None:
            from core.net_sniff import Sniffer
            _sniffer = Sniffer()
        return _sniffer


def merge_hosts(new_hosts) -> None:
    global _last_scan
    now = time.time()
    with _lock:
        for h in new_hosts:
            old = _hosts.get(h.ip)
            if old and old.trust == "trusted":
                h.trust = "trusted"   # trust decisions stick across rescans
            _hosts[h.ip] = h
        _last_scan = now


def record_history(pps: float) -> None:
    with _lock:
        _history.append((time.time(), pps))


def firewall_block(ip: str) -> str:
    """Add a Windows firewall rule blocking outbound+inbound to one IP.

    Requires admin; reports honestly when Windows refuses rather than
    pretending. Local-subnet-only is enforced in actions/net_radar.py.
    """
    import subprocess
    import sys
    if sys.platform != "win32":
        return "Firewall blocking is only implemented on Windows right now."
    name = f"JARVIS block {ip}"
    try:
        r = subprocess.run(
            ["netsh", "advfirewall", "firewall", "add", "rule",
             f"name={name}", "dir=out", "action=block", f"remoteip={ip}"],
            capture_output=True, text=True, timeout=10,
            creationflags=subprocess.CREATE_NO_WINDOW)
        ok_out = (r.returncode == 0)
        r2 = subprocess.run(
            ["netsh", "advfirewall", "firewall", "add", "rule",
             f"name={name} in", "dir=in", "action=block", f"remoteip={ip}"],
            capture_output=True, text=True, timeout=10,
            creationflags=subprocess.CREATE_NO_WINDOW)
        if ok_out and r2.returncode == 0:
            with _lock:
                _firewall["blocked"] += 1
            return f"Blocked {ip} at the firewall (in and out)."
        return (f"Windows refused the firewall rule (needs administrator): "
                f"{(r.stderr or r.stdout or '').strip()[:120]}")
    except Exception as e:
        return f"Could not modify the firewall: {e}"


def firewall_unblock(ip: str) -> str:
    import subprocess
    import sys
    name = f"JARVIS block {ip}"
    try:
        for rule in (name, name + " in"):
            subprocess.run(
                ["netsh", "advfirewall", "firewall", "delete", "rule", f"name={rule}"],
                capture_output=True, text=True, timeout=10,
                creationflags=subprocess.CREATE_NO_WINDOW)
        with _lock:
            _firewall["blocked"] = max(0, _firewall["blocked"] - 1)
        return f"Removed the firewall block on {ip}."
    except Exception as e:
        return f"Could not remove the firewall rule: {e}"


def summary() -> dict:
    """Everything the HUD panel needs for one refresh."""
    sn = sniffer()
    recent = sn.snapshot()
    now = time.time()
    pps = len([p for p in recent if p.t >= now - 2]) / 2.0
    record_history(pps)
    with _lock:
        hosts = [h.to_dict() for h in sorted(_hosts.values(), key=lambda x: x.ip)]
    return {
        "local_ip": net_probe.local_ip(),
        "cidr": net_probe.local_cidr(),
        "gateway": net_probe.default_gateway(),
        "wifi": net_probe.wifi_info(),
        "hosts": hosts,
        "packets": [{"t": round(p.t, 2), "src": p.src, "dst": p.dst,
                     "sport": p.sport, "dport": p.dport,
                     "proto": p.proto, "size": p.size} for p in list(recent)[-120:]],
        "sniffing": sn.running,
        "sniff": {"captured": len(recent), "bpf": sn.bpf},
        "firewall": dict(_firewall),
        "pps": round(pps, 1),
    }
