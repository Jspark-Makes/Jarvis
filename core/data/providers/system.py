from core.data.providers.base import BaseProvider
import psutil
class SystemProvider(BaseProvider):
    topic = "system.stats"
    interval_sec = 1.0
    def fetch(self) -> dict:
        from actions.system_monitor import get_live_telemetry
        telemetry = get_live_telemetry(cpu_interval=None)
        vm = psutil.virtual_memory()
        disk = psutil.disk_usage('/')
        telemetry.update({
            "cpu": telemetry["cpu_percent"],
            "ram": vm.percent,
            "gpu": telemetry["gpu_percent"],
            "temp": telemetry["cpu_temp_c"],
            "disk": disk.percent,
            "net": psutil.net_io_counters()._asdict(),
        })
        return telemetry
