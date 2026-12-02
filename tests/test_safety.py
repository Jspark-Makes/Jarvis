"""Regression tests for shared safety and diagnostics behavior."""
from __future__ import annotations

import json
import tempfile
import unittest
import unittest.mock
from pathlib import Path

from core import diagnostics
from core.diagnostics import run_diagnostics
from core.exceptions import ConfigError, JarvisError
from core.key_rotation import _valid_key
from memory.config_manager import _atomic_write_json


class SafetyTests(unittest.TestCase):
    def test_clean_checkout_runtime_folders_are_not_fatal(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for relative in ("config", "plugins", "jarvis/ui/dynamicbar"):
                (root / relative).mkdir(parents=True)
            for relative in ("main.py", "jarvis/ui/dynamicbar/window.py",
                             "jarvis/ui/dynamicbar/dashboard.html",
                             "jarvis/ui/dynamicbar/companion.html",
                             "jarvis/ui/dynamicbar/neo-bridge.js", "launch_jarvis.cmd"):
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
            with unittest.mock.patch.object(diagnostics, "BASE_DIR", root), \
                    unittest.mock.patch.object(diagnostics, "USER_DATA_DIR", root):
                paths = diagnostics.check_paths()
            by_check = {item.check: item.status for item in paths}
            self.assertEqual(by_check["path:logs"], "warning")
            self.assertEqual(by_check["path:memory"], "warning")
            self.assertNotIn("error", by_check.values())

    def test_typed_config_error_is_runtime_compatible(self) -> None:
        self.assertTrue(issubclass(ConfigError, JarvisError))
        self.assertTrue(issubclass(ConfigError, RuntimeError))

    def test_atomic_json_write_round_trips(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            _atomic_write_json(path, {"healthy": True, "count": 3})
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {
                "healthy": True,
                "count": 3,
            })
            self.assertFalse(list(Path(directory).glob("*.tmp")))

    def test_key_formats_are_provider_specific(self) -> None:
        self.assertTrue(_valid_key("gemini_api_key", "AQ." + "A" * 50))
        self.assertTrue(_valid_key("openrouter_api_key", "sk-or-" + "A" * 20))
        self.assertTrue(_valid_key("tmdb_api_key", "A" * 32))
        self.assertFalse(_valid_key("tmdb_api_key", "short"))

    def test_diagnostics_has_security_and_compile_findings(self) -> None:
        report = run_diagnostics()
        checks = {item["check"] for item in report["findings"]}
        self.assertIn("secret_protection", checks)
        self.assertIn("python_compile", checks)
        self.assertTrue(report["ok"])

class AutostartVbsTests(unittest.TestCase):
    # Guards the VBScript quoting bug that broke login auto-start with
    # "Expected end of statement" (800A0401) before the launcher ever ran.
    # VBScript escapes a literal double-quote by DOUBLING it, and shell.Run
    # re-parses the command, so the path needs three quotes on each side in
    # the generated source: the f-string delimiter plus the escaped literal.

    def test_generated_vbs_quotes_the_command_path(self) -> None:
        import inspect
        from core import autostart
        src = inspect.getsource(autostart._write_windows_vbs)
        # The generator must emit three quotes around the command path, not two.
        #
        # The path is no longer a literal {wrapper} placeholder: the generated
        # script resolves it from its own location (`here`), so the assertion
        # checks the quoting around that expression instead. The property being
        # guarded is unchanged - VBScript needs the doubled quotes or the file
        # fails to compile with "Expected end of statement" (800A0401).
        # The emitted line is:  cmd = """" & here & "<wrapper name>"""
        # i.e. four quotes (delimiter + escaped quote), the resolved folder, the
        # wrapper name, then three quotes to close. Check the shape, not the
        # exact spacing, so a reformat does not fail the test.
        self.assertIn('cmd = """" & here & "', src,
                      "VBScript needs doubled quotes around the command path")
        self.assertIn("wrapper.name", src,
                      "the generated command must name the wrapper")


class PackagedAutostartTests(unittest.TestCase):
    def test_frozen_windows_startup_launches_installed_executable(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import patch
        from core import autostart

        with patch.object(autostart, "_IS_WINDOWS", True), \
                patch.object(autostart.sys, "frozen", True, create=True), \
                patch.object(autostart.sys, "executable",
                             r"C:\Program Files\Neo\Neo.exe"), \
                patch.object(autostart, "_ps_run", return_value=SimpleNamespace(
                    returncode=0, stdout="OK", stderr="")) as run, \
                patch.object(autostart, "is_enabled", return_value=True), \
                patch.object(autostart, "_write_windows_wrapper") as wrapper:
            result = autostart._enable_windows()

        command = run.call_args.args[0]
        self.assertTrue(result.ok)
        self.assertTrue(result.enabled)
        self.assertIn("-Execute 'C:\\Program Files\\Neo\\Neo.exe'", command)
        self.assertIn("-WorkingDirectory 'C:\\Program Files\\Neo'", command)
        self.assertIn("-AtLogOn", command)
        wrapper.assert_not_called()

    def test_installer_registers_startup_before_optional_launch(self) -> None:
        source = (Path(__file__).resolve().parent.parent /
                  "packaging" / "JARVIS.iss").read_text(encoding="utf-8")
        register = source.index('Parameters: "--enable-autostart"')
        launch = source.index('Description: "Launch Neo"')
        self.assertLess(register, launch)
        self.assertIn("Flags: runhidden waituntilterminated", source[register:launch])

    def test_vbs_file_on_disk_compiles_if_present(self) -> None:
        import subprocess
        from pathlib import Path
        vbs = Path(__file__).resolve().parent.parent / "launch_jarvis_silent.vbs"
        if not vbs.exists():
            self.skipTest("no VBS generated on this platform")
        cscript = Path("C:/Windows/System32/cscript.exe")
        if not cscript.exists():
            self.skipTest("cscript not available")
        # //nologo, then just SYNTAX-check by running it; a compile error
        # exits non-zero and used to print 'Expected end of statement'.
        proc = subprocess.run(
            [str(cscript), "//nologo", str(vbs)],
            capture_output=True, text=True, timeout=30,
        )
        self.assertNotIn("Expected end of statement", proc.stdout + proc.stderr)

if __name__ == "__main__":
    unittest.main()
