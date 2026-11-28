"""
System Monitor — background metric checks with voice alert support.
Zero subprocess calls on all platforms — uses ctypes/pynvml/psutil/wmi only.
"""
import ctypes
from functools import lru_cache
import platform
import threading
import time

import psutil

_OS = platform.system()  # "Windows" | "Darwin" | "Linux"

DEFAULT_THRESHOLDS = {
    "cpu":  90.0,
    "ram":  90.0,
    "temp": 85.0,
    "gpu":  95.0,
}

_COOLDOWN   = 300
_CPU_STREAK = 3

# ── NVML DLL cache (Windows: nvml.dll, Linux: libnvidia-ml.so.1) ─────────────
_nvml_lib: object = None
_nvml_ok:  object = None   # None=untested  True=works  False=unavailable
_sensor_cache_lock = threading.Lock()
_sensor_cache_time = 0.0
_sensor_cache: tuple[float | None, float | None] = (None, None)


def _wmi_rows(namespace: str, query: str, fields: tuple[str, ...]) -> list[dict]:
    """Read a small WMI query on Windows without starting a shell process."""
    if _OS != "Windows":
        return []
    try:
        import pythoncom  # type: ignore
        import win32com.client  # type: ignore

        pythoncom.CoInitialize()
        try:
            locator = win32com.client.Dispatch("WbemScripting.SWbemLocator")
            service = locator.ConnectServer(".", namespace)
            rows = service.ExecQuery(query)
            return [
                {field: getattr(row, field, None) for field in fields}
                for row in rows
            ]
        finally:
            pythoncom.CoUninitialize()
    except Exception:
        return []


@lru_cache(maxsize=1)
def _get_cpu_name() -> str | None:
    if _OS == "Windows":
        try:
            import winreg
            key_path = r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key_path) as key:
                name, _ = winreg.QueryValueEx(key, "ProcessorNameString")
            if name and str(name).strip():
                return " ".join(str(name).split())
        except Exception:
            pass
        rows = _wmi_rows(
            r"root\cimv2", "SELECT Name FROM Win32_Processor", ("Name",)
        )
        if rows and rows[0].get("Name"):
            return " ".join(str(rows[0]["Name"]).split())
    processor = platform.processor().strip()
    if processor:
        return processor
    if platform.system() == "Linux":
        try:
            with open("/proc/cpuinfo", encoding="utf-8", errors="replace") as cpuinfo:
                for line in cpuinfo:
                    if line.lower().startswith(("model name", "hardware")):
                        _, _, value = line.partition(":")
                        if value.strip():
                            return " ".join(value.split())
        except OSError:
            pass
    return None


@lru_cache(maxsize=1)
def _get_gpu_name() -> str | None:
    rows = _wmi_rows(
        r"root\cimv2", "SELECT Name FROM Win32_VideoController", ("Name",)
    )
    names = list(dict.fromkeys(
        " ".join(str(row["Name"]).split())
        for row in rows if row.get("Name") and str(row["Name"]).strip()
    ))
    return "; ".join(names) if names else None


def _hardware_monitor_temperatures() -> tuple[float | None, float | None]:
    """Read CPU/GPU sensor temperatures exposed by Libre/Open Hardware Monitor."""
    global _sensor_cache, _sensor_cache_time
    now = time.monotonic()
    with _sensor_cache_lock:
        if now - _sensor_cache_time < 2.0:
            return _sensor_cache
        cpu_values: list[tuple[int, float]] = []
        gpu_values: list[float] = []
        for namespace in (r"root\LibreHardwareMonitor", r"root\OpenHardwareMonitor"):
            rows = _wmi_rows(
                namespace,
                "SELECT Name, SensorType, Value FROM Sensor WHERE SensorType='Temperature'",
                ("Name", "SensorType", "Value"),
            )
            if not rows:
                continue
            for row in rows:
                try:
                    value = float(row.get("Value"))
                except (TypeError, ValueError):
                    continue
                name = str(row.get("Name") or "").lower()
                if "gpu" in name or "graphics" in name:
                    gpu_values.append(value)
                elif any(tag in name for tag in ("cpu", "tctl", "tdie", "package", "core")):
                    preference = 0 if any(tag in name for tag in ("package", "tdie", "tctl")) else 1
                    cpu_values.append((preference, value))
        cpu_temp = min(cpu_values, key=lambda item: item[0])[1] if cpu_values else None
        gpu_temp = max(gpu_values) if gpu_values else None
        _sensor_cache = cpu_temp, gpu_temp
        _sensor_cache_time = now
        return _sensor_cache


def _nvml_gpu() -> float:
    """GPU utilisation via NVML — zero subprocess on all platforms."""
    global _nvml_lib, _nvml_ok
    if _nvml_ok is False:
        return -1.0
    try:
        class _Util(ctypes.Structure):
            _fields_ = [("gpu", ctypes.c_uint), ("memory", ctypes.c_uint)]

        if _nvml_lib is None:
            if _OS == "Windows":
                candidates = ("nvml", r"C:\Windows\System32\nvml.dll")
                _load = ctypes.WinDLL
            else:
                candidates = (
                    "libnvidia-ml.so.1",
                    "libnvidia-ml.so",
                    "libnvidia-ml.dylib",
                )
                _load = ctypes.CDLL
            for name in candidates:
                try:
                    lib = _load(name)
                    lib.nvmlInit_v2()
                    _nvml_lib = lib
                    break
                except Exception:
                    continue

        if _nvml_lib is None:
            _nvml_ok = False
            return -1.0

        dev = ctypes.c_void_p()
        _nvml_lib.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(dev))
        u = _Util()
        _nvml_lib.nvmlDeviceGetUtilizationRates(dev, ctypes.byref(u))
        _nvml_ok = True
        return float(u.gpu)
    except Exception:
        _nvml_ok = False
        return -1.0


def _get_gpu_usage() -> float:
    # pynvml — subprocess-free, works everywhere if installed
    try:
        import pynvml  # type: ignore
        pynvml.nvmlInit()
        h = pynvml.nvmlDeviceGetHandleByIndex(0)
        return float(pynvml.nvmlDeviceGetUtilizationRates(h).gpu)
    except Exception:
        pass

    usage = _nvml_gpu()
    if usage >= 0:
        return usage
    if _OS == "Windows":
        rows = _wmi_rows(
            r"root\cimv2",
            "SELECT Name, UtilizationPercentage "
            "FROM Win32_PerfFormattedData_GPUPerformanceCounters_GPUEngine",
            ("Name", "UtilizationPercentage"),
        )
        three_d = []
        all_engines = []
        for row in rows:
            try:
                value = float(row.get("UtilizationPercentage"))
            except (TypeError, ValueError):
                continue
            all_engines.append(value)
            if "engtype_3d" in str(row.get("Name") or "").lower():
                three_d.append(value)
        values = three_d or all_engines
        if values:
            return min(100.0, max(0.0, sum(values)))
    return -1.0


def _get_cpu_temp() -> float:
    monitored_cpu, _ = _hardware_monitor_temperatures()
    if monitored_cpu is not None:
        return monitored_cpu

    # psutil — works on Linux; occasionally Windows with proper drivers
    try:
        temps = psutil.sensors_temperatures()
        for name in ["k10temp", "zenpower", "coretemp", "cpu_thermal", "acpitz",
                     "cpu-thermal", "zenpower", "it8688"]:
            if name in temps and temps[name]:
                return temps[name][0].current
        for entries in temps.values():
            if entries:
                return entries[0].current
    except Exception:
        pass

    # Windows: wmi module (pure Python COM, zero subprocess)
    if _OS == "Windows":
        try:
            rows = _wmi_rows(
                r"root\wmi",
                "SELECT CurrentTemperature FROM MSAcpi_ThermalZoneTemperature",
                ("CurrentTemperature",),
            )
            if rows and rows[0].get("CurrentTemperature") is not None:
                return float(rows[0]["CurrentTemperature"]) / 10.0 - 273.15
        except Exception:
            pass

    return -1.0


def _get_gpu_temp() -> float | None:
    try:
        import pynvml  # type: ignore
        pynvml.nvmlInit()
        handle = pynvml.nvmlDeviceGetHandleByIndex(0)
        return float(pynvml.nvmlDeviceGetTemperature(
            handle, pynvml.NVML_TEMPERATURE_GPU
        ))
    except Exception:
        pass

    try:
        if _nvml_lib is not None:
            dev = ctypes.c_void_p()
            _nvml_lib.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(dev))
            _nvml_lib.nvmlDeviceGetTemperature.restype = ctypes.c_uint
            value = _nvml_lib.nvmlDeviceGetTemperature(dev, 0)
            if value:
                return float(value)
    except Exception:
        pass
    _, monitored_gpu = _hardware_monitor_temperatures()
    return monitored_gpu


def get_live_telemetry(*, cpu_interval: float | None = 0.2) -> dict:
    """Return live readings; pass None for non-blocking UI/provider sampling."""
    cpu = psutil.cpu_percent(interval=cpu_interval)
    ram  = psutil.virtual_memory()
    cpu_temp = _get_cpu_temp()
    gpu  = _get_gpu_usage()
    gpu_temp = _get_gpu_temp()
    return {
        "cpu_percent": round(cpu, 1),
        "cpu_name": _get_cpu_name(),
        "ram_percent": round(ram.percent, 1),
        "ram_used_gb": round(ram.used / 1024 ** 3, 1),
        "ram_total_gb": round(ram.total / 1024 ** 3, 1),
        "cpu_temp_c": round(cpu_temp, 1) if cpu_temp > 0 else None,
        "gpu_name": _get_gpu_name(),
        "gpu_percent": round(gpu, 1) if gpu >= 0 else None,
        "gpu_temp_c": round(gpu_temp, 1) if gpu_temp is not None and gpu_temp > 0 else None,
    }


def get_system_status() -> dict:
    """Snapshot of current system metrics for the system_status tool."""
    status = get_live_telemetry()

    boot_time   = psutil.boot_time()
    uptime_secs = time.time() - boot_time
    uptime_h    = int(uptime_secs // 3600)
    uptime_m    = int((uptime_secs % 3600) // 60)

    status.update({
        "uptime": f"{uptime_h}h {uptime_m}m",
        "process_count": len(psutil.pids()),
    })
    return status


class SystemMonitor:
    """
    Stateful monitor — cooldown state persists across session reconnections.
    Call check() periodically; returns a [SYSTEM_ALERT] string or None.
    """

    def __init__(self, thresholds: dict | None = None):
        self.thresholds   = {**DEFAULT_THRESHOLDS, **(thresholds or {})}
        self._last_alert: dict[str, float] = {}
        self._cpu_streak  = 0

    def _can_alert(self, key: str) -> bool:
        return (time.monotonic() - self._last_alert.get(key, 0)) > _COOLDOWN

    def _record(self, key: str):
        self._last_alert[key] = time.monotonic()

    def check(self) -> str | None:
        try:
            cpu  = psutil.cpu_percent(interval=None)
            ram  = psutil.virtual_memory().percent
            temp = _get_cpu_temp()
            gpu  = _get_gpu_usage()
        except Exception:
            return None

        alerts: list[str] = []

        if cpu >= self.thresholds["cpu"]:
            self._cpu_streak += 1
            if self._cpu_streak >= _CPU_STREAK and self._can_alert("cpu"):
                alerts.append(
                    f"[SYSTEM_ALERT] CPU usage has been critically high ({cpu:.0f}%) "
                    "for several seconds. Warn the user in their language and suggest "
                    "closing heavy applications."
                )
                self._record("cpu")
                self._cpu_streak = 0
        else:
            self._cpu_streak = 0

        if ram >= self.thresholds["ram"] and self._can_alert("ram"):
            alerts.append(
                f"[SYSTEM_ALERT] RAM is at {ram:.0f}% — nearly exhausted. "
                "Warn the user in their language and suggest freeing memory."
            )
            self._record("ram")

        if temp > 0 and temp >= self.thresholds["temp"] and self._can_alert("temp"):
            alerts.append(
                f"[SYSTEM_ALERT] CPU temperature is {temp:.0f}°C — above the safe limit. "
                "Warn the user in their language and advise reducing system load "
                "or checking cooling."
            )
            self._record("temp")

        if gpu >= 0 and gpu >= self.thresholds["gpu"] and self._can_alert("gpu"):
            alerts.append(
                f"[SYSTEM_ALERT] GPU load is at {gpu:.0f}%. "
                "Briefly inform the user in their language."
            )
            self._record("gpu")

        return " ".join(alerts) if alerts else None
