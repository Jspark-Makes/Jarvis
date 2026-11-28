"""Thin, honest wrappers over psutil + Windows APIs.

RULES OF THIS FILE
    * Every function returns a value or None — never a made-up value. "No
      battery" and "battery at 0%" must be different answers.
    * Optional dependencies are imported inside the function, so the tools page
      can list a module as unavailable instead of the whole app failing to start.
    * Windows-only calls are guarded by `IS_WINDOWS`; the app still starts and
      reports "not supported on this OS" rather than crashing on a non-Windows box.
"""

from __future__ import annotations

import os
import platform
import shutil
import socket
import time
from pathlib import Path
from typing import Any, Optional

IS_WINDOWS = os.name == "nt"
GB = 1024 ** 3
MB = 1024 ** 2

# Measured on the target machine: `powershell` resolves through App Paths and
# costs ~0.4 s more per call than the full path, on EVERY query.
POWERSHELL = (r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
              if IS_WINDOWS else "powershell")


def run_ps(command: str, timeout: float = 20.0) -> str:
    """One PowerShell round trip, no window, absolute exe path."""
    import subprocess
    out = subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-Command",
                          command], capture_output=True, text=True, timeout=timeout,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return out.stdout or ""


def has_psutil() -> tuple[bool, str]:
    try:
        import psutil  # noqa: F401
        return True, ""
    except Exception as exc:
        return False, f"psutil is not installed ({exc})"


import threading

# Hardware identity does not change between polls, but querying it costs a
# PowerShell round trip (~2.5 s for the GPU on this machine). A short TTL cache
# lets the 1 s Performance poll reuse it while still noticing a device change
# within a minute. Warmed in the background so no UI thread ever waits for it.
_STATIC_TTL = 60.0
_static: dict[str, tuple[float, Any]] = {}
_static_lock = threading.Lock()


def _cached(key: str, producer) -> Any:
    now = time.time()
    with _static_lock:
        hit = _static.get(key)
        if hit and now - hit[0] < _STATIC_TTL:
            return hit[1]
    value = producer()
    with _static_lock:
        _static[key] = (now, value)
    return value


def warm_static_cache() -> None:
    """Pre-load GPU/drive-health identity on a daemon thread at startup."""
    def _warm() -> None:
        try:
            _cached("gpu", lambda: gpu_info(full=False))
            _cached("drive_health", drive_health)
            if IS_WINDOWS:
                _cached("battery_cim", battery_cim)
        except Exception:
            pass
    threading.Thread(target=_warm, daemon=True, name="jarvis-hw-warm").start()


def human_bytes(n: float | int | None) -> str:
    if n is None:
        return "—"
    value = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(value) < 1024 or unit == "TB":
            return f"{value:.0f} {unit}" if unit in ("B", "KB") else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TB"


def human_duration(seconds: float | int | None) -> str:
    if seconds is None:
        return "—"
    secs = int(max(0, seconds))
    days, rem = divmod(secs, 86400)
    hours, rem = divmod(rem, 3600)
    minutes = rem // 60
    if days:
        return f"{days}d {hours}h {minutes}m"
    if hours:
        return f"{hours}h {minutes}m"
    return f"{minutes}m"


# ── OS / hardware identity ──────────────────────────────────────────────────
def os_info() -> dict[str, Any]:
    info: dict[str, Any] = {
        "system": platform.system(),
        "release": platform.release(),
        "version": platform.version(),
        "machine": platform.machine(),
        "python": platform.python_version(),
        "hostname": socket.gethostname(),
        "user": os.environ.get("USERNAME") or os.environ.get("USER") or "",
    }
    if IS_WINDOWS:
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                                r"SOFTWARE\Microsoft\Windows NT\CurrentVersion") as key:
                for name, key_name in (("product", "ProductName"), ("edition", "EditionID"),
                                       ("build", "CurrentBuild"),
                                       ("display_version", "DisplayVersion"),
                                       ("install_date", "InstallDate")):
                    try:
                        value, _ = winreg.QueryValueEx(key, key_name)
                        if name == "install_date" and isinstance(value, int):
                            info[name] = time.strftime("%Y-%m-%d", time.localtime(value))
                        else:
                            info[name] = str(value)
                    except OSError:
                        continue
        except Exception:
            pass
    return info


def cpu_info() -> dict[str, Any]:
    """Brand string, cores and speed. None where the OS does not report it."""
    out: dict[str, Any] = {
        "cores_logical": os.cpu_count() or None,
        "cores_physical": None,
        "brand": platform.processor() or "",
        "freq_mhz": None,
    }
    if IS_WINDOWS:
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                                r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
                brand, _ = winreg.QueryValueEx(key, "ProcessorNameString")
                out["brand"] = str(brand).strip()
                try:
                    mhz, _ = winreg.QueryValueEx(key, "~MHz")
                    out["freq_mhz"] = int(mhz)
                except OSError:
                    pass
        except Exception:
            pass
    if has_psutil()[0]:
        import psutil
        try:
            out["cores_physical"] = psutil.cpu_count(logical=False)
        except Exception:
            pass
        if out["freq_mhz"] is None:
            try:
                freq = psutil.cpu_freq()
                out["freq_mhz"] = int(freq.max or freq.current) if freq else None
            except Exception:
                pass
    return out


def memory_info() -> dict[str, Any]:
    ok, _ = has_psutil()
    if not ok:
        return {}
    import psutil
    vm = psutil.virtual_memory()
    return {
        "total_bytes": vm.total,
        "used_bytes": vm.used,
        "available_bytes": vm.available,
        "percent": vm.percent,
        "total_gb": round(vm.total / GB, 1),
        "used_gb": round(vm.used / GB, 1),
        "available_gb": round(vm.available / GB, 1),
    }


def gpu_info(*, full: bool = True) -> list[dict[str, Any]]:
    """Every GPU Windows reports, with VRAM. Empty list when none is found.

    Three sources, in order of reliability on Windows:
      1. Win32_VideoController via PowerShell (works without extra packages)
      2. nvidia-smi, for the current utilisation figure PowerShell cannot give
    """
    gpus: list[dict[str, Any]] = []
    if IS_WINDOWS:
        try:
            import json
            import subprocess
            data = json.loads(run_ps(
                "Get-CimInstance Win32_VideoController | "
                "Select-Object Name,AdapterRAM,DriverVersion,Status | "
                "ConvertTo-Json -Compress", timeout=12) or "[]")
            if isinstance(data, dict):
                data = [data]
            for item in data:
                vram = item.get("AdapterRAM")
                gpus.append({
                    "name": str(item.get("Name") or "GPU").strip(),
                    "vram_bytes": int(vram) if isinstance(vram, (int, float)) and vram > 0 else None,
                    "driver": str(item.get("DriverVersion") or ""),
                    "status": str(item.get("Status") or ""),
                    "util_percent": None,
                })
        except Exception:
            pass
    if not full:
        return gpus
    util = _nvidia_util()
    if util is not None:
        for gpu in gpus:
            if "nvidia" in gpu["name"].lower():
                gpu["util_percent"] = util
                break
    return gpus


def gpu_cached() -> list[dict[str, Any]]:
    """GPU names/VRAM from the TTL cache — safe to call once per second."""
    return _cached("gpu", lambda: gpu_info(full=False))


def drive_health_cached() -> list[dict[str, Any]]:
    return _cached("drive_health", drive_health)


def _nvidia_util() -> Optional[float]:
    try:
        import subprocess
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=utilization.gpu", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=4,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        first = (out.stdout or "").strip().splitlines()
        return float(first[0]) if first else None
    except Exception:
        return None


def temperature_c() -> Optional[float]:
    """Highest reported sensor temperature, or None. Windows rarely exposes any."""
    if not has_psutil()[0]:
        return None
    try:
        import psutil
        sensors = getattr(psutil, "sensors_temperatures", None)
        if sensors is None:
            return None
        temps = sensors() or {}
        values = [row.current for sheet in temps.values() for row in sheet
                  if getattr(row, "current", None)]
        return round(max(values), 1) if values else None
    except Exception:
        return None


def battery() -> Optional[dict[str, Any]]:
    if not has_psutil()[0]:
        return battery_cim()
    try:
        import psutil
        b = psutil.sensors_battery()
    except Exception:
        return battery_cim()
    if b is None:
        return battery_cim()
    secs = b.secsleft if isinstance(b.secsleft, (int, float)) else None
    healthy = None
    if IS_WINDOWS:
        healthy = _battery_wear()
    return {"percent": round(b.percent, 1), "plugged": bool(b.power_plugged),
            "seconds_left": int(secs) if secs and secs > 0 else None,
            "health_percent": healthy}


def _battery_wear() -> Optional[float]:
    """Design vs full-charge capacity -> a health percentage, when reported."""
    try:
        values = [int(v) for v in run_ps(
            "(Get-CimInstance -Namespace root/WMI -ClassName BatteryStaticData | "
            "Select-Object -First 1 -ExpandProperty DesignedCapacity);"
            "(Get-CimInstance -Namespace root/WMI -ClassName BatteryFullChargedCapacity | "
            "Select-Object -First 1 -ExpandProperty FullChargedCapacity)",
            timeout=10).split() if v.isdigit()]
        if len(values) == 2 and values[0] > 0:
            return round(100.0 * values[1] / values[0], 1)
    except Exception:
        pass
    return None


def battery_cim() -> Optional[dict[str, Any]]:
    """Battery level/state from Win32_Battery — a fallback for psutil."""
    if not IS_WINDOWS:
        return None
    try:
        import json
        data = json.loads(run_ps(
            "Get-CimInstance Win32_Battery | Select-Object EstimatedChargeRemaining,"
            "BatteryStatus | ConvertTo-Json -Compress", timeout=10) or "null")
        if isinstance(data, list):
            data = data[0] if data else None
        if not data:
            return None
        level = data.get("EstimatedChargeRemaining")
        if level is None:
            return None
        return {"percent": round(float(level), 1),
                "plugged": int(data.get("BatteryStatus") or 0) in (2, 6, 7, 8, 9),
                "seconds_left": None, "health_percent": _battery_wear()}
    except Exception:
        return None


def drives() -> list[dict[str, Any]]:
    """One entry per fixed drive; `health` stays None when SMART is unavailable."""
    out: list[dict[str, Any]] = []
    if not has_psutil()[0]:
        return out
    import psutil
    for part in psutil.disk_partitions(all=False):
        try:
            usage = psutil.disk_usage(part.mountpoint)
        except Exception:
            continue
        out.append({
            "device": part.device,
            "mount": part.mountpoint,
            "fstype": part.fstype,
            "total_bytes": usage.total,
            "used_bytes": usage.used,
            "free_bytes": usage.free,
            "percent": usage.percent,
            "health": None,
        })
    return out


def drive_health() -> list[dict[str, Any]]:
    """Physical disk status from Windows' own storage classes (WMI).

    `Status` is how Windows' storage stack describes the disk ("OK" or a
    failure state). It is not a prediction — the UI must not call it one.
    """
    if not IS_WINDOWS:
        return []
    try:
        import json
        data = json.loads(run_ps(
            "Get-PhysicalDisk | Select-Object FriendlyName,MediaType,HealthStatus,"
            "OperationalStatus,Size | ConvertTo-Json -Compress", timeout=15) or "[]")
        if isinstance(data, dict):
            data = [data]
        return [{"name": str(d.get("FriendlyName") or "disk"),
                 "media": str(d.get("MediaType") or ""),
                 "health": str(d.get("HealthStatus") or ""),
                 "status": str(d.get("OperationalStatus") or ""),
                 "size_bytes": d.get("Size")} for d in data]
    except Exception:
        return []


def uptime_seconds() -> Optional[float]:
    if not has_psutil()[0]:
        return None
    try:
        import psutil
        return max(0.0, time.time() - psutil.boot_time())
    except Exception:
        return None


def top_processes(limit: int = 8, *, by: str = "memory") -> list[dict[str, Any]]:
    """Busiest processes right now. CPU% is psutil's per-process reading."""
    if not has_psutil()[0]:
        return []
    import psutil
    rows: list[dict[str, Any]] = []
    for proc in psutil.process_iter(["pid", "name", "memory_info", "cpu_percent"]):
        try:
            info = proc.info
            mem = info["memory_info"].rss if info["memory_info"] else 0
            rows.append({"pid": info["pid"], "name": info["name"] or "?",
                         "mem_bytes": int(mem),
                         "cpu_percent": round(float(info["cpu_percent"] or 0.0), 1)})
        except Exception:
            continue
    key = (lambda p: p["cpu_percent"]) if by == "cpu" else (lambda p: p["mem_bytes"])
    rows.sort(key=key, reverse=True)
    return rows[:max(1, int(limit))]


def disk_io_rates(sample_seconds: float = 1.0) -> dict[str, float]:
    """Read/write MB/s over a short sample. Blocks briefly by design."""
    if not has_psutil()[0]:
        return {}
    try:
        import psutil
        a = psutil.disk_io_counters()
        if a is None:
            return {}
        time.sleep(max(0.05, sample_seconds))
        b = psutil.disk_io_counters()
        if b is None:
            return {}
        dt = max(0.05, sample_seconds)
        return {"read_mbps": round((b.read_bytes - a.read_bytes) / MB / dt, 2),
                "write_mbps": round((b.write_bytes - a.write_bytes) / MB / dt, 2)}
    except Exception:
        return {}


def disk_usage_of(path: str | Path) -> Optional[dict[str, Any]]:
    try:
        import psutil
        usage = psutil.disk_usage(str(path))
        return {"total_bytes": usage.total, "used_bytes": usage.used,
                "free_bytes": usage.free, "percent": usage.percent}
    except Exception:
        pass
    try:
        usage = shutil.disk_usage(str(path))
        return {"total_bytes": usage.total, "used_bytes": usage.used,
                "free_bytes": usage.free,
                "percent": round(100 * usage.used / usage.total, 1)}
    except Exception:
        return None
