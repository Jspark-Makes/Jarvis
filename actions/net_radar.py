# -*- coding: utf-8 -*-
"""
actions/net_radar.py — the Network Radar tool surface.

SAFETY MODEL
    * Read-only operations (status, hosts, connections, port_scan of a LOCAL
      host) need no confirmation.
    * Packet capture and firewall changes are CONFIRM-GATED through the HUD:
      the model can request them, but they only run after the user presses
      CONFIRM. Same mechanism as shutdown and disk cleanup.
    * Every operation is restricted to the local subnet. The guard function
      checks again inside each action — the model cannot aim this at public
      IPs even by mistake.
    * Payloads are never captured or stored anywhere in this feature; only
      5-tuples, sizes and timestamps (see core/net_sniff.py).
"""

from __future__ import annotations

import ipaddress

from core import net_probe, net_state
from core.net_state import sniffer


def _local_guard(ip: str) -> bool:
    """True only if ip belongs to the local subnet (or loopback)."""
    try:
        ipaddr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if ipaddr.is_loopback:
        return True
    try:
        net = ipaddress.ip_network(net_probe.local_cidr(), strict=False)
    except ValueError:
        return False
    return ipaddr in net


def _human(n: float) -> str:
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


def _push_snapshot(player=None) -> None:
    if player is None:
        return
    try:
        import json
        if hasattr(player, "show_panel"):
            player.show_panel("netradar")
        if hasattr(player, "eval_js"):
            player.eval_js("window.pySetNetRadar(" + json.dumps(net_state.summary()) + ");")
    except Exception as e:
        print(f"[net_radar] push failed: {e}")


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = (parameters.get("action") or "status").strip().lower()
    ip = (parameters.get("ip") or parameters.get("target") or "").strip()
    flt = (parameters.get("filter") or parameters.get("bpf") or "").strip()

    if action in ("open", "show", "panel"):
        if player and hasattr(player, "show_panel"):
            player.show_panel("netradar")
        import threading
        threading.Thread(target=_push_snapshot, args=(player,), daemon=True).start()
        return "Opening the network radar, sir."

    if action in ("status", "summary"):
        s = net_state.summary()
        wifi = s["wifi"] or {}
        return (f"IP {s['local_ip']} on {s['cidr']}, gateway {s['gateway'] or 'unknown'}. "
                f"{len(s['hosts'])} device(s) known."
                + (f" Connected to {wifi['ssid']} at {wifi['signal']}." if wifi.get("ssid") else ""))

    if action in ("hosts", "devices", "scan", "who"):
        import threading
        hosts = net_probe.discover(deep=True)
        net_state.merge_hosts(hosts)
        threading.Thread(target=_push_snapshot, args=(player,), daemon=True).start()
        if not hosts:
            return "I could not find any devices on the local network."
        parts = []
        for h in hosts[:10]:
            name = h.hostname or h.vendor or ""
            ports = f", ports {','.join(map(str, h.open_ports))}" if h.open_ports else ""
            parts.append(f"{h.ip}{(' (' + name + ')') if name else ''}{ports} [{h.trust}]")
        return f"{len(hosts)} device(s) on the network: " + "; ".join(parts) + "."

    if action in ("unknown", "suspicious", "weird"):
        import threading
        hosts = net_probe.discover(deep=True)
        net_state.merge_hosts(hosts)
        threading.Thread(target=_push_snapshot, args=(player,), daemon=True).start()
        flagged = [h for h in hosts if h.trust in ("unknown", "flagged")]
        if not flagged:
            return "Nothing unusual — every device I can see is trusted."
        parts = [f"{h.ip} ({h.vendor or h.hostname or 'unidentified'})"
                 f"{', ports ' + ','.join(map(str, h.open_ports)) if h.open_ports else ''}"
                 for h in flagged[:8]]
        return f"{len(flagged)} unrecognized device(s): " + "; ".join(parts) + "."

    if action in ("connections", "traffic"):
        pkts = sniffer().snapshot()
        if not pkts:
            return ("No captured traffic — packet capture is off. Ask me to "
                    "start sniffing and confirm it on the HUD.")
        buckets = {}
        for p in pkts:
            key = (f"{p.src}:{p.sport} → {p.dst}:{p.dport} ({p.proto})"
                   if p.sport else f"{p.src} → {p.dst} ({p.proto})")
            buckets[key] = buckets.get(key, 0) + p.size
        top = sorted(buckets.items(), key=lambda kv: kv[1], reverse=True)[:8]
        return ("Busiest connections: "
                + "; ".join(f"{k} {_human(v)}" for k, v in top) + ".")

    if action in ("port_scan", "probe"):
        if not _local_guard(ip):
            return "I only scan devices on the local network, sir."
        ports = net_probe.port_scan(ip)
        return f"{ip}: {', '.join(map(str, ports))} open." if ports else f"{ip}: no common ports open."

    if action in ("sniff_start", "sniff", "capture"):
        # Confirm-gated: the model asks, the user approves on the HUD.
        def _do_start() -> str:
            ok, msg = sniffer().start(bpf=flt)
            if not ok:
                return f"Capture could not start: {msg}"
            _push_snapshot(player)
            return ("Packet capture started" + (f" with filter '{flt}'" if flt else "") +
                    ". Only headers are recorded — contents are never stored.")
        from core import confirm
        return confirm.request(
            "net_sniff",
            "Start packet capture?",
            "JARVIS wants to capture network packet headers on this machine. "
            "Contents are never recorded; only addresses, ports and sizes.",
            _do_start,
        )

    if action in ("sniff_stop", "stop_capture"):
        sniffer().stop()
        _push_snapshot(player)
        return "Packet capture stopped."

    if action in ("block", "firewall_block"):
        if not _local_guard(ip):
            return "I only block devices on the local network, sir."
        def _do_block() -> str:
            return net_state.firewall_block(ip)
        from core import confirm
        return confirm.request(
            f"net_block_{ip}",
            f"Block {ip} at the firewall?",
            ("This adds Windows firewall rules blocking all traffic to and from "
             f"{ip}. The device loses network access until unblocked."),
            _do_block,
        )

    if action == "unblock":
        if not _local_guard(ip):
            return "That address is not on the local network."
        return net_state.firewall_unblock(ip)

    if action in ("trust", "mark_trusted"):
        # Trust is a user decision: the model proposes it, only the user's
        # confirm press applies it.
        with net_state._lock:
            host = net_state._hosts.get(ip)
        if not host:
            return f"I don't know the device {ip} yet — scan first."
        def _do_trust() -> str:
            host.trust = "trusted"
            return f"{ip} is now marked as trusted."
        from core import confirm
        return confirm.request(
            f"net_trust_{ip}",
            f"Trust {host.ip}?",
            f"Mark {host.vendor or host.hostname or host.ip} as a trusted device?",
            _do_trust,
        )

    return ("I can show status, list devices, find unknown hosts, show the "
            "busiest connections, probe one local device, start or stop packet "
            "capture, or block/unblock a local device at the firewall.")
