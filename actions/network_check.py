"""
network_check — connectivity diagnosis with graceful degradation.

Order: raw-IP TCP probe (rules out Layer-2/route trouble), then DNS resolve,
then an HTTPS HEAD. Each layer is reported separately, so "Wi-Fi works but
the internet is down" becomes an explicit statement instead of a guess.

Pure stdlib — no requests/netifaces, so the tool works even on machines where
optional dependencies are absent.
"""
from __future__ import annotations

import socket
import urllib.error
import urllib.request
from datetime import datetime

_PROBE_IP = "208.67.222.123"   # OpenDNS resolver — a raw IP, needs no DNS to reach
_PROBE_PORT = 53               # DNS over TCP — always open on a resolver


def _resolve_dns(host: str = "pypi.org", timeout: float = 3.0) -> bool:
    try:
        socket.setdefaulttimeout(timeout)
        host_ip_or_none = socket.gethostbyname(host)
        return bool(host_ip_or_none)
    except OSError:
        return False


def _http_head(url: str = "https://pypi.org/simple/", timeout: float = 4.0) -> str:
    req = urllib.request.Request(url, method="HEAD",
                                 headers={"User-Agent": "JARVIS-net-check"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return f"ok (HEAD {getattr(r, 'status', 200)})"
    except urllib.error.HTTPError as e:
        return f"http-{e.code} (a reply — we ARE online)"
    except Exception as exc:
        return f"error ({exc.__class__.__name__})"


def _tcp_reachable(ip: str, port: int = 53, timeout: float = 2.5) -> bool:
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True
    except OSError:
        return False


def network_check(parameters: dict, player=None, **_kw) -> str:
    raw_ip = _tcp_reachable(_PROBE_IP)
    dns_ok = _resolve_dns()
    http = _http_head()
    online = dns_ok and not http.startswith("error")

    now = datetime.now().strftime("%H:%M:%S")
    parts = [
        f"raw IP {'reachable' if raw_ip else 'unreachable'}",
        f"DNS {'ok' if dns_ok else 'failing'}",
        f"HTTPS {http}",
    ]
    extras = ""
    if not raw_ip:
        extras = ("\nNo route even to a raw IP on :53 — looks like Layer-2/LAN "
                  "trouble (Wi-Fi radio off, adapter down, or no cable).")
    elif not dns_ok:
        extras = "\nIP is fine but DNS is failing — resolver or firewall issue."
    elif not online:
        extras = "\nIP and DNS fine but HTTPS unreachable — proxy or firewall issue."

    return (f"Internet {'UP' if online else 'DOWN'} at {now}: "
            + ", ".join(parts) + "." + extras)
