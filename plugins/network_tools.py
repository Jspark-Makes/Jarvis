"""
JARVIS Plugin — Network Diagnostics & Speed Tools.
Performs ping latency tests, checks local/public IP, and measures network telemetry.
"""

import socket
import subprocess
import requests
import psutil
import time

PLUGIN = {
    "name": "network_tools",
    "description": (
        "Runs network latency ping tests, retrieves public and local IP addresses, "
        "and measures current bandwidth usage. "
        "Use this tool when the user asks: 'ping google', 'what is my IP address', "
        "'check network latency', 'is internet working', 'test network speed'."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": ["ping", "ip_info", "bandwidth", "speed_check"],
                "description": "Action to perform: ping, ip_info, bandwidth, or speed_check.",
            },
            "host": {
                "type": "STRING",
                "description": "Target hostname or IP for ping (default: 8.8.8.8 or google.com).",
            },
        },
        "required": ["action"],
    },
}

def _ping(host: str = "google.com") -> str:
    target = host.strip() or "google.com"
    try:
        cmd = ["ping", "-n", "3", target]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=8)
        if res.returncode == 0:
            lines = [l.strip() for l in res.stdout.split("\n") if "Average =" in l or "ms" in l]
            summary = " | ".join(lines[-2:]) if lines else "Host is responding."
            return f"Ping to {target} successful: {summary}"
        return f"Ping to {target} failed. Host unreachable."
    except Exception as e:
        return f"Ping error: {e}"

def _get_ip_info() -> str:
    local_ip = "127.0.0.1"
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        local_ip = s.getsockname()[0]
        s.close()
    except Exception:
        pass

    public_ip = "Unknown"
    try:
        r = requests.get("https://api.ipify.org?format=json", timeout=5)
        public_ip = r.json().get("ip", "Unknown")
    except Exception:
        pass

    return f"Network IP Information:\n• Local IP: {local_ip}\n• Public IP: {public_ip}"

def _get_bandwidth() -> str:
    try:
        net1 = psutil.net_io_counters()
        time.sleep(1.0)
        net2 = psutil.net_io_counters()
        down_kbps = (net2.bytes_recv - net1.bytes_recv) / 1024.0
        up_kbps = (net2.bytes_sent - net1.bytes_sent) / 1024.0
        return f"Current Network Traffic:\n• Download: {down_kbps:.1f} KB/s\n• Upload: {up_kbps:.1f} KB/s"
    except Exception as e:
        return f"Error reading bandwidth: {e}"

def run(parameters: dict, player=None, session_memory=None) -> str:
    action = (parameters.get("action") or "ip_info").lower().strip()
    host = (parameters.get("host") or "google.com").strip()

    if action == "ping":
        res = _ping(host)
    elif action == "ip_info":
        res = _get_ip_info()
    elif action in ("bandwidth", "speed_check"):
        res = _get_bandwidth()
    else:
        res = f"Unknown network action: '{action}'."

    if player:
        try: player.write_log(f"NETWORK: {res}")
        except Exception: pass
    return res
