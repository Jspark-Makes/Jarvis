"""Tests for the OpenCode CLI bridge."""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from actions.opencode_bridge import opencode_run


class OpenCodeBridgeTests(unittest.TestCase):
    def test_requires_a_prompt(self) -> None:
        self.assertIn("coding task", opencode_run({}))

    def test_rejects_a_missing_working_directory(self) -> None:
        with tempfile.TemporaryDirectory() as parent:
            missing = str(Path(parent) / "missing")
            result = opencode_run({"prompt": "Do the task", "dir": missing})
        self.assertIn("working directory is unavailable", result)

    def test_reports_when_opencode_is_not_installed(self) -> None:
        with mock.patch("actions.opencode_bridge.shutil.which", return_value=None):
            result = opencode_run({"prompt": "Do the task"})
        self.assertIn("not installed", result)

    def test_runs_in_the_selected_directory_and_extracts_json_text(self) -> None:
        with tempfile.TemporaryDirectory() as work_dir:
            stdout = json.dumps({
                "type": "text",
                "part": {"type": "text", "text": "Updated the project."},
            })
            completed = mock.Mock(returncode=0, stdout=stdout, stderr="")
            with (
                mock.patch("actions.opencode_bridge.shutil.which", return_value="opencode"),
                mock.patch("actions.opencode_bridge.subprocess.run", return_value=completed) as run,
            ):
                result = opencode_run({
                    "prompt": "Add a safe logger; don't run unrelated commands",
                    "dir": work_dir,
                })

        self.assertEqual(result, "Updated the project.")
        args, kwargs = run.call_args
        self.assertEqual(args[0][0:2], ["opencode", "run"])
        self.assertEqual(args[0][2], "Add a safe logger; don't run unrelated commands")
        self.assertEqual(kwargs["cwd"], str(Path(work_dir).resolve()))
        self.assertEqual(kwargs["timeout"], 300)

    def test_surfaces_nonzero_exit_diagnostic(self) -> None:
        completed = mock.Mock(returncode=2, stdout="", stderr="authentication failed")
        with (
            mock.patch("actions.opencode_bridge.shutil.which", return_value="opencode"),
            mock.patch("actions.opencode_bridge.subprocess.run", return_value=completed),
        ):
            result = opencode_run({"prompt": "Do the task"})
        self.assertIn("exit code 2", result)
        self.assertIn("authentication failed", result)

    def test_reports_timeout(self) -> None:
        with (
            mock.patch("actions.opencode_bridge.shutil.which", return_value="opencode"),
            mock.patch(
                "actions.opencode_bridge.subprocess.run",
                side_effect=subprocess.TimeoutExpired("opencode", 300),
            ),
        ):
            result = opencode_run({"prompt": "Do the task"})
        self.assertIn("timed out", result)


if __name__ == "__main__":
    unittest.main()
