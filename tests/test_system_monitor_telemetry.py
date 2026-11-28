import unittest
from unittest import mock

from actions import system_monitor


class SystemTelemetryTests(unittest.TestCase):
    def test_windows_gpu_usage_uses_engine_counter_when_nvml_is_unavailable(self):
        rows = [
            {"Name": "pid_1_luid_0x00000000_0x0000_eng_0_engtype_3D", "UtilizationPercentage": 32},
            {"Name": "pid_2_luid_0x00000000_0x0000_eng_1_engtype_3D", "UtilizationPercentage": 27},
            {"Name": "pid_2_luid_0x00000000_0x0000_eng_2_engtype_Copy", "UtilizationPercentage": 90},
        ]
        with (
            mock.patch.object(system_monitor, "_OS", "Windows"),
            mock.patch.object(system_monitor, "_nvml_gpu", return_value=-1.0),
            mock.patch.object(system_monitor, "_wmi_rows", return_value=rows),
        ):
            self.assertEqual(system_monitor._get_gpu_usage(), 59.0)

    def test_live_telemetry_includes_device_names_and_separate_temperatures(self):
        ram = mock.Mock(percent=64.2, used=8 * 1024**3, total=16 * 1024**3)
        with (
            mock.patch.object(system_monitor.psutil, "cpu_percent", return_value=18.5),
            mock.patch.object(system_monitor.psutil, "virtual_memory", return_value=ram),
            mock.patch.object(system_monitor, "_get_cpu_name", return_value="AMD Ryzen 7"),
            mock.patch.object(system_monitor, "_get_gpu_name", return_value="AMD Radeon"),
            mock.patch.object(system_monitor, "_get_cpu_temp", return_value=57.0),
            mock.patch.object(system_monitor, "_get_gpu_usage", return_value=41.0),
            mock.patch.object(system_monitor, "_get_gpu_temp", return_value=63.0),
        ):
            result = system_monitor.get_live_telemetry(cpu_interval=None)

        self.assertEqual(result["cpu_name"], "AMD Ryzen 7")
        self.assertEqual(result["gpu_name"], "AMD Radeon")
        self.assertEqual(result["gpu_percent"], 41.0)
        self.assertEqual(result["cpu_temp_c"], 57.0)
        self.assertEqual(result["gpu_temp_c"], 63.0)

    def test_sensor_provider_cpu_and_gpu_temperatures_are_separated(self):
        rows = [
            {"Name": "CPU Tctl/Tdie", "SensorType": "Temperature", "Value": 61.5},
            {"Name": "GPU Core", "SensorType": "Temperature", "Value": 54.0},
        ]
        with (
            mock.patch.object(system_monitor, "_OS", "Windows"),
            mock.patch.object(system_monitor, "_sensor_cache_time", 0.0),
            mock.patch.object(system_monitor, "_wmi_rows", return_value=rows),
        ):
            cpu_temp, gpu_temp = system_monitor._hardware_monitor_temperatures()

        self.assertEqual(cpu_temp, 61.5)
        self.assertEqual(gpu_temp, 54.0)


if __name__ == "__main__":
    unittest.main()
