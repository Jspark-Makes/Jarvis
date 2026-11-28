from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import sandbox_manager as sm


class SandboxManagerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.old_root = sm.ROOT
        sm.ROOT = Path(self.tmp.name) / "sandboxes"
        self.addCleanup(setattr, sm, "ROOT", self.old_root)

    def test_restricted_workspace_lifecycle(self):
        with patch.object(sm, "_docker_status", return_value=(False, "Docker unavailable", [])):
            created = sm.create("QA task")
            self.assertTrue(created["ok"])
            state = sm.status()
            self.assertEqual(state["backend"], "restricted")
            self.assertFalse(state["isolated"])
            self.assertFalse(state["execution_enabled"])
            self.assertEqual(state["workspaces"][0]["id"], created["workspace"])
            refused = sm.run(created["workspace"], "python:latest", ["python", "-V"])
            self.assertFalse(refused["ok"])
            self.assertIn("not an isolated runner", refused["error"])
            self.assertFalse(sm.delete(created["workspace"])["ok"])
            self.assertTrue(sm.delete(created["workspace"], confirmed=True)["ok"])

    def test_workspace_id_cannot_escape_root(self):
        self.assertFalse(sm.reset(".." )["ok"])
        self.assertFalse(sm.delete("task-../../outside", confirmed=True)["ok"])

    def test_docker_runner_never_uses_unlisted_image(self):
        created = sm.create()
        with patch.object(sm, "_docker_status", return_value=(True, "ready", ["python:3.12-slim"])), \
             patch.object(sm, "_docker", return_value="docker"):
            result = sm.run(created["workspace"], "unknown:latest", ["python", "-V"])
        self.assertFalse(result["ok"])
        self.assertIn("already present", result["error"])

    def test_import_skips_credentials_and_export_needs_confirmation(self):
        created = sm.create()
        source = Path(self.tmp.name) / "sample-project"
        source.mkdir()
        (source / "main.py").write_text("print('ok')", "utf-8")
        (source / ".env").write_text("SECRET=should-not-copy", "utf-8")
        (source / "credentials.json").write_text("{}", "utf-8")
        result = sm.import_folder(created["workspace"], str(source), confirmed=True)
        self.assertTrue(result["ok"])
        self.assertEqual(result["files"], 1)
        self.assertFalse((sm.ROOT / created["workspace"] / "project" / ".env").exists())
        self.assertFalse(sm.export_files(created["workspace"], ["project/main.py"])["ok"])
        export_root = Path(self.tmp.name) / "exports"
        with patch.object(sm, "EXPORT_ROOT", export_root):
            exported = sm.export_files(created["workspace"], ["project/main.py"], confirmed=True)
        self.assertTrue(exported["ok"])
        self.assertEqual((export_root / created["workspace"] / "project" / "main.py").read_text("utf-8"), "print('ok')")

    def test_docker_command_has_restrictive_defaults(self):
        created = sm.create()

        class FakeProcess:
            returncode = 0
            def communicate(self, timeout=None):
                return "ok\n", ""

        with patch.object(sm, "_docker_status", return_value=(True, "ready", ["python:3.12-slim"])), \
             patch.object(sm, "_docker", return_value="docker"), \
             patch.object(sm.subprocess, "Popen", return_value=FakeProcess()) as popen:
            result = sm.run(created["workspace"], "python:3.12-slim", ["sh", "-lc", "echo ok"])
        self.assertTrue(result["ok"])
        argv = popen.call_args.args[0]
        self.assertIn("--network=none", argv)
        self.assertIn("--read-only", argv)
        self.assertIn("--cap-drop=ALL", argv)
        self.assertIn("--memory=1536m", argv)
        self.assertIn("--pids-limit=128", argv)



if __name__ == "__main__":
    unittest.main()
