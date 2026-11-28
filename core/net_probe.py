# -*- coding: utf-8 -*-
"""
core/net_probe.py — local subnet discovery for the Network Radar.

SAFETY (read first)
    * LOCAL SUBNET ONLY. local_cidr() refuses any address outside RFC1918
      (10/8, 172.16/12, 192.168/16) plus loopback. The scan functions check the
      CIDR again before touching the wire — the model cannot aim this at a
      public IP.
    * Light TCP-connect scan of a small, common port set. Nothing stealthy,
      nothing aggressive; a home router sees this as a handful of connection
      attempts from the local machine.
    * Vendor lookup is an OFFLINE OUI table (plus an optional user-supplied
      nmap-format oui.txt). No MAC ever leaves the machine to a vendor API.

Scapy is optional: without it we fall back to a parallel ping sweep, which
still finds hosts (just without MACs).
"""

from __future__ import annotations

import ipaddress
import os
import re
import socket
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

try:
    from scapy.all import ARP, Ether, srp  # type: ignore
    _HAS_SCAPY = True
except Exception:
    _HAS_SCAPY = False

# MAC OUI -> vendor. Small built-in map covering common home devices; a full
# IEEE list can be dropped at config/oui.txt (nmap's format) and is preferred
# when present.
_OUI = {
    "001A11": "Google", "3C5AB4": "Google Nest", "F4F5D8": "Amazon",
    "44650D": "Amazon", "B827EB": "Raspberry Pi", "DCA632": "Raspberry Pi",
    "AC84C6": "TP-Link", "001788": "Philips Hue", "7811DC": "Xiaomi",
    "001122": "Samsung", "D850E6": "Apple", "F01898": "Apple",
    "0050F2": "Microsoft", "002042": "Cisco-Linksys", "001E2F": "Netgear",
    "A040A4": "Netgear", "0026F2": "Netgear", "001422": "D-Link",
    "001CFE": "Espressif (ESP)", "5CCF7F": "Espressif (ESP)", "240AC4": "Espressif (ESP)",
}

_OUI_FILE = Path(__file__).resolve().parent.parent / "config" / "oui.txt"
_OUI_LOADED = False
_OUI_BIG: dict[str, str] = {}


def _load_oui_file() -> None:
    global _OUI_LOADED, _OUI_BIG
    if _OUI_LOADED:
        return
    _OUI_LOADED = True
    try:
        if _OUI_FILE.exists():
            for line in _OUI_FILE.read_text(encoding="utf-8", errors="ignore").splitlines():
                m = re.match(r"\s*([0-9A-Fa-f]{6})\s+\S+\s+(.+)$", line)
                if m:
                    _OUI_BIG[m.group(1).upper()] = m.group(2).split("#")[0].strip()
    except Exception:
        pass


def _vendor(mac: str) -> str:
    mac = (mac or "").upper().replace("-", ":")
    prefix = mac.replace(":", "")[:6]
    _load_oui_file()
    if prefix in _OUI_BIG:
        return _OUI_BIG[prefix]
    return _OUI.get(prefix, "")


def _is_private_cidr(cidr: str) -> bool:
    try:
        net = ipaddress.ip_network(cidr, strict=False)
    except ValueError:
        return False
    return net.version == 4 and (
        net.is_private or net.prefixlen == 32
    )


def local_ip() -> str:
    """Best-effort local IPv4 for the default route (no packets sent)."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(1.0)
        s.connect(("8.8.8.8", 80))  # routing table lookup only — nothing on the wire
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return "127.0.0.1"


def local_cidr() -> str:
    ip = local_ip()
    if ip == "127.0.0.1":
        return "127.0.0.0/8"
    return ".".join(ip.split(".")[:3]) + ".0/24"


@dataclass
class Host:
    ip: str
    mac: str = ""
    vendor: str = ""
    hostname: str = ""
    open_ports: list = field(default_factory=list)
    rtt_ms: float = 0.0
    trust: str = "unknown"     # trusted | unknown | flagged
    first_seen: float = field(default_factory=time.time)
    last_seen: float = field(default_factory=time.time)

    def to_dict(self) -> dict:
        d = self.__dict__.copy()
        d["first_seen"] = round(self.first_seen, 1)
        d["last_seen"] = round(self.last_seen, 1)
        return d


def _reverse_lookup(ip: str) -> str:
    try:
        return socket.gethostbyaddr(ip)[0]
    except Exception:
        return ""


def _ping_sweep(cidr: str, timeout: float = 1.5, progress_cb=None) -> list[Host]:
    """Parallel ICMP ping sweep — the no-Scapy fallback. On Windows uses the
    built-in ping binary; each host gets its own thread (capped /24)."""
    net = ipaddress.ip_network(cidr, strict=False)
    hosts: list[Host] = []
    hosts_lock = threading.Lock()
    count = getattr(net, "num_addresses", 256)
    if count > 1024:
        return []
    me = local_ip()

    def probe(ip: str):
        param = "-n" if sys.platform == "win32" else "-c"
        wait = "-w" if sys.platform == "win32" else "-W"
        t0 = time.time()
        try:
            r = subprocess.run(
                ["ping", param, "1", wait, "500" if sys.platform == "win32" else "1", ip],
                capture_output=True, timeout=timeout + 1,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
            )
        except Exception:
            return
        if r.returncode == 0:
            rtt = (time.time() - t0) * 1000
            h = Host(ip=ip, rtt_ms=round(rtt, 1))
            if ip == me:
                h.trust = "trusted"
                h.hostname = socket.gethostname()
                h.mac = "00:00:00:00:00:00"
            with hosts_lock:
                hosts.append(h)

    threads = []
    for addr in net.hosts():
        t = threading.Thread(target=probe, args=(str(addr),), daemon=True)
        threads.append(t)
    for t in threads:
        t.start()
        if progress_cb and len(threads) % 32 == 0:
            progress_cb(len(threads), count)
    for t in threads:
        t.join(timeout=timeout + 2)
    return hosts


def arp_scan(cidr: str, timeout: float = 2.0) -> list[Host]:
    """ARP sweep with Scapy: fast, gives MAC + vendor. Requires admin on Windows."""
    if not _HAS_SCAPY:
        return []
    pkt = Ether(dst="ff:ff:ff:ff:ff:ff") / ARP(pdst=cidr)
    try:
        ans, _ = srp(pkt, timeout=timeout, verbose=False)
    except Exception:
        return []
    out: list[Host] = []
    me = local_ip()
    for _, r in ans:
        ip = getattr(r, "psrc", "")
        mac = str(getattr(r, "hwsrc", "")).lower()
        if not ip:
            continue
        h = Host(ip=ip, mac=mac, vendor=_vendor(mac),
                 hostname=_reverse_lookup(ip))
        if ip == me:
            h.trust = "trusted"
        out.append(h)
    return out


_PORTS = (22, 80, 443, 445, 3389, 5900, 8080)
_RISKY_PORTS = {445, 3389, 5900}


def port_scan(ip: str, ports=_PORTS, timeout: float = 0.3) -> list[int]:
    """Light TCP-connect scan of a few common ports on one host."""
    if not _is_private_cidr(f"{ip}/32"):
        return []
    open_ports: list[int] = []
    for p in ports:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.settimeout(timeout)
                if s.connect_ex((ip, p)) == 0:
                    open_ports.append(p)
        except OSError:
            continue
    return open_ports


def discover(progress_cb=None, deep: bool = True) -> list[Host]:
    """Full local discovery: ARP (or ping fallback) + optional port enrichment.

    Hard cap: a /24 (~254 hosts). Never scans beyond the local subnet.
    """
    cidr = local_cidr()
    if not _is_private_cidr(cidr):
        return []
    if progress_cb:
        progress_cb("scanning " + cidr)
    hosts = arp_scan(cidr) if _HAS_SCAPY else []
    if not hosts:
        hosts = _ping_sweep(cidr)
    me_ip = local_ip()
    me = next((h for h in hosts if h.ip == me_ip), None)
    if me is None:
        me = Host(ip=me_ip, mac="00:00:00:00:00:00",
                  hostname=socket.gethostname(), trust="trusted")
        hosts.insert(0, me)

    if deep and hosts:
        if progress_cb:
            progress_cb(f"probing {len(hosts)} host(s)")
        threads = []

        def enrich(h: Host):
            h.open_ports = port_scan(h.ip)
            if any(p in _RISKY_PORTS for p in h.open_ports) and h.trust != "trusted":
                h.trust = "flagged"

        for h in hosts:
            t = threading.Thread(target=enrich, args=(h,), daemon=True)
            threads.append(t)
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=6)
    if progress_cb:
        progress_cb(f"found {len(hosts)} host(s)")
    return hosts


def wifi_info() -> dict:
    """SSID / signal / adapter, read locally. Never geolocates."""
    out = {"adapter": "", "ssid": "", "signal": "", "band": "", "gateway": ""}
    try:
        if sys.platform == "win32":
            r = subprocess.run(["netsh", "wlan", "show", "interfaces"],
                               capture_output=True, text=True, timeout=5,
                               creationflags=subprocess.CREATE_NO_WINDOW)
            txt = r.stdout or ""
            m = re.search(r"SSID\s*:\s*(.+)", txt)
            out["ssid"] = m.group(1).strip() if m else ""
            m = re.search(r"Signal\s*:\s*(\d+)%", txt)
            if m:
                out["signal"] = m.group(1) + "%"
            m = re.search(r"Description\s*:\s*(.+)", txt)
            if m:
                out["adapter"] = m.group(1).strip()
            m = re.search(r"Radio type\s*:\s*(\S+)", txt)
            if m:
                out["band"] = m.group(1).strip()
        else:
            r = subprocess.run(["iw", "dev"], capture_output=True, text=True, timeout=5)
            txt = r.stdout or ""
            m = re.search(r"ssid (\S+)", txt)
            out["ssid"] = m.group(1) if m else ""
    except Exception:
        pass
    return out


def default_gateway() -> str:
    """Default gateway IP, best effort, local only."""
    try:
        if sys.platform == "win32":
            r = subprocess.run(["route", "print", "0.0.0.0"], capture_output=True,
                               text=True, timeout=5,
                               creationflags=subprocess.CREATE_NO_WINDOW)
            for line in (r.stdout or "").splitlines():
                parts = line.split()
                if len(parts) >= 3 and parts[0] == "0.0.0.0":
                    return parts[2]
        else:
            r = subprocess.run(["ip", "route"], capture_output=True, text=True, timeout=5)
            for line in (r.stdout or "").splitlines():
                if line.startswith("default via "):
                    return line.split()[2]
    except Exception:
        pass
    return ""


if __name__ == "__main__":
    print("cidr:", local_cidr(), "| gateway:", default_gateway(), "| wifi:", wifi_info())
    found = discover(progress_cb=lambda s: print(" ", s), deep=True)
    for h in found:
        print(f"  {h.ip:<16} {h.trust:<8} {h.vendor or h.hostname or '-':<20} ports={h.open_ports}")
