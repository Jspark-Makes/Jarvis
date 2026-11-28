"""PC Health and Performance Monitor — read-only (Level 1), always.

WHAT THIS PRODUCES
    `health_report()`  a structured snapshot plus a list of warnings, each with
                       the evidence that produced it and a recommendation.
    `performance()`    the live figures the Performance page plots.

HONESTY RULES
    * A warning is only emitted from a measured value. No extrapolation.
    * Temperature is None on most Windows machines (no driver exposes it);
      the UI says "not reported by this hardware", never "cool".
    * Disk "health" is whatever Windows' storage stack reports. It is labelled
      as a status, not a prediction of failure.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from jarvis_core.tools import sysinfo


def _warning(level: str, title: str, detail: str, fix: str) -> dict[str, str]:
    return {"severity": level, "title": title, "detail": detail, "recommendation": fix}


def health_report() -> dict[str, Any]:
    os_info = sysinfo.os_info()
    cpu = sysinfo.cpu_info()
    mem = sysinfo.memory_info()
    disks = sysinfo.drives()
    bat = sysinfo.battery()
    temp = sysinfo.temperature_c()
    gpus = sysinfo.gpu_cached()
    dh = sysinfo.drive_health_cached()
    for disk in disks:
        for phys in dh:
            if phys.get("health"):
                disk["health"] = phys["health"]
                break

    uptime = sysinfo.uptime_seconds()
    warnings: list[dict[str, str]] = []

    if mem.get("percent", 0) >= 90:
        warnings.append(_warning(
            "high", "Memory almost full",
            f"{mem['percent']}% of {mem['total_gb']} GB is in use.",
            "Close unused apps, or use Performance → top processes to find the cause."))
    for disk in disks:
        if disk["percent"] >= 95:
            warnings.append(_warning(
                "critical", f"Drive {disk['mount']} nearly full",
                f"{sysinfo.human_bytes(disk['free_bytes'])} free "
                f"({100 - disk['percent']:.0f}% of {sysinfo.human_bytes(disk['total_bytes'])}).",
                "Open Smart Cleanup to preview reclaimable space."))
        elif disk["percent"] >= 88:
            warnings.append(_warning(
                "medium", f"Drive {disk['mount']} is filling up",
                f"{100 - disk['percent']:.0f}% free.",
                "Run Disk Analyzer to see what is large."))
    if bat and bat.get("health_percent") is not None and bat["health_percent"] < 70:
        warnings.append(_warning(
            "medium", "Battery capacity has degraded",
            f"Full-charge capacity is {bat['health_percent']}% of its design value.",
            "This is normal wear. Consider a battery replacement if runtime is short."))
    if temp is not None and temp >= 90:
        warnings.append(_warning(
            "high", "High CPU temperature",
            f"Reported temperature {temp} °C.",
            "Check vents and fans; close heavy workloads."))
    for phys in dh:
        status = str(phys.get("health") or "").lower()
        if status and status not in ("healthy", "ok", "unknown", ""):
            warnings.append(_warning(
                "critical", f"Storage reports {phys.get('health')}",
                f"{phys.get('name')} — OperationalStatus: {phys.get('status') or 'unknown'}",
                "Back up important data now and check the drive with the manufacturer's tool."))
    if not gpus:
        warnings.append(_warning(
            "info", "No GPU reported",
            "Windows did not return a video controller.",
            "Virtual machines and some remote sessions report none; nothing is wrong."))

    if not warnings:
        warnings.append(_warning("ok", "No problems detected",
                                 "Every measured value is within normal range.",
                                 "Nothing to do."))

    return {
        "ok": True,
        "os": os_info,
        "cpu": cpu,
        "memory": mem,
        "gpus": gpus,
        "drives": disks,
        "disk_health": dh,
        "battery": bat,
        "temperature_c": temp,
        "uptime_seconds": uptime,
        "uptime_human": sysinfo.human_duration(uptime),
        "warnings": warnings,
    }


def health_text(report: dict[str, Any] | None = None) -> str:
    """A short spoken/printed summary of `health_report()`."""
    r = report or health_report()
    os_info, mem = r["os"], r.get("memory") or {}
    parts = [
        f"{os_info.get('product') or os_info.get('system')} {os_info.get('release')}, "
        f"{os_info.get('machine')}",
    ]
    if mem:
        parts.append(f"RAM {mem['used_gb']}/{mem['total_gb']} GB ({mem['percent']}%)")
    for disk in r.get("drives") or []:
        parts.append(f"{disk['mount'].rstrip(chr(92))}: {disk['percent']}% used")
    parts.append(f"uptime {r.get('uptime_human')}")
    if r.get("battery"):
        b = r["battery"]
        parts.append(f"battery {b['percent']}% "
                     f"({'on AC' if b['plugged'] else 'on battery'})")
    warn = [w for w in r.get("warnings") or [] if w["severity"] not in ("ok", "info")]
    tail = ("No problems detected." if not warn
            else " Attention: " + "; ".join(w["title"] for w in warn) + ".")
    return "PC health: " + ", ".join(parts) + "." + tail


def status_text() -> str:
    """One-line live status used by the offline system-status intent."""
    sample = performance(sample_io=False)
    mem = sample.get("memory") or {}
    parts = [f"CPU {sample.get('cpu_percent') if sample.get('cpu_percent') is not None else 'unavailable'}"]
    if mem:
        parts.append(
            f"RAM {mem.get('used_gb')}/{mem.get('total_gb')} GB "
            f"({mem.get('percent')}%)"
        )
    uptime = sysinfo.uptime_seconds()
    parts.append(f"uptime {sysinfo.human_duration(uptime)}")
    try:
        disk = disk_report()
        if disk.get("ok"):
            parts.append(
                f"disk {disk['percent']}% used ({disk['free']} free)"
            )
    except Exception:
        pass
    battery = sysinfo.battery()
    if battery:
        parts.append(
            f"battery {battery['percent']}%"
            f" ({'on AC' if battery['plugged'] else 'on battery'})"
        )
    return "System status: " + " | ".join(parts)


def performance(sample_io: bool = False) -> dict[str, Any]:
    """A single live sample for the Performance page and the voice lane."""
    cpu_pct = None
    per_core: list[float] = []
    ram = sysinfo.memory_info()
    try:
        import psutil
        cpu_pct = round(psutil.cpu_percent(interval=None), 1)
        per_core = [round(c, 1) for c in (psutil.cpu_percent(interval=None, percpu=True) or [])]
    except Exception:
        pass

    net = {}
    try:
        import psutil
        counters = psutil.net_io_counters()
        if counters:
            net = {"bytes_sent": counters.bytes_sent, "bytes_recv": counters.bytes_recv}
    except Exception:
        pass

    return {
        "ok": True,
        "cpu_percent": cpu_pct,
        "per_core": per_core,
        "memory": ram,
        "swap": _swap(),
        "gpus": [{"name": g["name"], "util_percent": g.get("util_percent"),
                  "vram_bytes": g.get("vram_bytes")} for g in sysinfo.gpu_info()],
        "temperature_c": sysinfo.temperature_c(),
        "battery": sysinfo.battery(),
        "uptime_seconds": sysinfo.uptime_seconds(),
        "network": net,
        "disk_io": sysinfo.disk_io_rates(0.25) if sample_io else None,
        "top_by_cpu": sysinfo.top_processes(6, by="cpu"),
        "top_by_memory": sysinfo.top_processes(6, by="memory"),
    }


def _swap() -> dict[str, Any] | None:
    try:
        import psutil
        swap = psutil.swap_memory()
        return {"total_bytes": swap.total, "used_bytes": swap.used,
                "percent": round(swap.percent, 1)}
    except Exception:
        return None


def performance_text(sample: dict[str, Any] | None = None) -> str:
    s = sample or performance()
    cpu = "unavailable" if s["cpu_percent"] is None else f"{s['cpu_percent']}%"
    mem = s.get("memory") or {}
    bits = [f"CPU {cpu}"]
    if mem:
        bits.append(f"RAM {mem.get('percent')}% ({mem.get('used_gb')}/{mem.get('total_gb')} GB)")
    if s.get("temperature_c") is not None:
        bits.append(f"{s['temperature_c']} °C")
    top = (s.get("top_by_cpu") or [])[:3]
    if top:
        bits.append("busiest: " + ", ".join(f"{p['name']} {p['cpu_percent']}%" for p in top))
    return " · ".join(bits)


def disk_report(path: str | Path = "C:\\") -> dict[str, Any]:
    import psutil
    try:
        usage = psutil.disk_usage(str(path))
        return {"ok": True, "path": str(path),
                "total": sysinfo.human_bytes(usage.total),
                "used": sysinfo.human_bytes(usage.used),
                "free": sysinfo.human_bytes(usage.free),
                "percent": usage.percent}
    except Exception as exc:
        return {"ok": False, "error": f"cannot read {path}: {exc}"}
