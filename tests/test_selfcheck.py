"""Safety and workflow tests for staged self-repair."""

from __future__ import annotations

import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from core.permissions import needs_confirm
from core.selfcheck import applier, detector, fixer, repair, rollback


ROOT = Path(__file__).resolve().parent.parent


class SelfcheckTests(unittest.TestCase):
    def test_scan_skips_backups_and_unrendered_templates(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "src").mkdir()
            (root / "output" / "backups").mkdir(parents=True)
            (root / "src" / "live.py").write_text("value = 1\n", encoding="utf-8")
            (root / "output" / "backups" / "old.py").write_text("value = 2\n", encoding="utf-8")
            (root / "src" / "templates").mkdir()
            (root / "src" / "templates" / "generated.py").write_text(
                "value = %(value)s\n", encoding="utf-8")

            self.assertEqual([p.relative_to(root).as_posix() for p in detector._walk(root)],
                             ["src/live.py"])

    def test_scan_accepts_python_utf8_bom(self):
        with tempfile.TemporaryDirectory(dir=ROOT / "tests") as source_dir:
            source = Path(source_dir) / "bom_source.py"
            source.write_bytes(b"\xef\xbb\xbfvalue = 1\n")
            report = detector.Report()

            tree = detector._check_syntax(source, report)

            self.assertIsNotNone(tree)
            self.assertEqual(report.findings, [])

    def test_large_file_size_is_maintenance_warning_not_runtime_critical(self):
        with tempfile.TemporaryDirectory(dir=ROOT / "tests") as source_dir:
            source = Path(source_dir) / "large_source.py"
            source.write_text("value = 1\n" * 2001, encoding="utf-8")
            report = detector.Report()

            detector._check_size(source, detector.ast.parse("value = 1"), report)

            self.assertEqual(len(report.findings), 1)
            self.assertEqual(report.findings[0].severity, "high")

    def test_source_path_must_be_python_inside_project(self):
        with tempfile.NamedTemporaryFile(suffix=".py") as outside:
            with self.assertRaisesRegex(ValueError, "inside the project"):
                fixer.validate_source_path(outside.name)

        with self.assertRaisesRegex(ValueError, "Python source files"):
            fixer.validate_source_path(ROOT / "web_ui" / "index.html")

    def test_invalid_proposal_ids_cannot_escape_staging_directory(self):
        self.assertIsNone(fixer.read_proposal("../../outside"))
        self.assertFalse(fixer.delete_proposal("../../outside"))
        self.assertTrue(needs_confirm("selfcheck_apply"))

    def test_syntax_repair_refuses_source_that_already_parses(self):
        with self.assertRaisesRegex(ValueError, "already parses"):
            fixer.stage_syntax_quote_fix(
                ROOT / "tests" / "test_selfcheck.py",
                (ROOT / "tests" / "test_selfcheck.py").read_text(encoding="utf-8"),
            )

    def test_safe_repair_scan_stages_but_does_not_modify_source(self):
        original = (
            '"Broken module header\n'
            "Descriptive header line\n"
            "\n"
            "def good():\n"
            "    return True\n"
        )
        with tempfile.TemporaryDirectory(dir=ROOT / "tests") as source_dir, \
                tempfile.TemporaryDirectory() as proposal_dir:
            source = Path(source_dir) / "broken.py"
            source.write_text(original, encoding="utf-8")
            report = detector.Report(
                findings=[detector.Finding(
                    kind="syntax",
                    severity="critical",
                    path=source.relative_to(ROOT).as_posix(),
                    line=1,
                    message="SyntaxError: unterminated string literal",
                    fix_hint="restore missing triple-quote on the file header",
                )],
                files_scanned=1,
            )
            with patch.object(repair.detector, "detect", return_value=report), \
                    patch.object(fixer, "PROPOSALS_DIR", Path(proposal_dir)):
                scanned, _plans, staged, skipped = repair.scan_and_stage_safe_repairs()

                self.assertIs(scanned, report)
                self.assertEqual(len(staged), 1)
                self.assertEqual(skipped, [])
                proposal = fixer.read_proposal(staged[0].id)
                self.assertIsNotNone(proposal)
                self.assertNotEqual(proposal.patch_payload["new_content"], original)
                self.assertEqual(source.read_text(encoding="utf-8"), original)

    def test_apply_and_rollback_are_snapshotted_and_path_confined(self):
        with tempfile.TemporaryDirectory(dir=ROOT / "tests") as source_dir, \
                tempfile.TemporaryDirectory() as proposal_dir, \
                tempfile.TemporaryDirectory() as snapshot_dir:
            source = Path(source_dir) / "repair_target.py"
            original = "value = 1\n"
            source.write_text(original, encoding="utf-8")
            prop = fixer.Proposal(
                id="0123456789abcdef",
                path=source.relative_to(ROOT).as_posix(),
                kind="test_repair",
                reason="test only",
                original_sha=fixer._hash(original),
                patch_kind="replace_file",
                patch_payload={"new_content": "value = 2\n"},
                created_at=1.0,
            )

            with ExitStack() as stack:
                stack.enter_context(patch.object(fixer, "PROPOSALS_DIR", Path(proposal_dir)))
                stack.enter_context(patch.object(applier, "SNAPSHOTS_DIR", Path(snapshot_dir)))
                stack.enter_context(patch.object(rollback, "SNAPSHOTS_DIR", Path(snapshot_dir)))
                fixer.write_proposal(prop)

                ok, message = applier.apply_proposal(prop.id)
                self.assertTrue(ok, message)
                self.assertEqual(source.read_text(encoding="utf-8"), "value = 2\n")

                snapshots = rollback.list_snapshots()
                self.assertEqual(len(snapshots), 1)
                ok, message = rollback.restore(snapshots[0][0].name)
                self.assertTrue(ok, message)
                self.assertEqual(source.read_text(encoding="utf-8"), original)

                ok, message = rollback.restore(str(source))
                self.assertFalse(ok)
                self.assertIn("snapshot file name", message)

    def test_stale_source_rejects_repair_application(self):
        original = "value = 1\n"
        with tempfile.TemporaryDirectory(dir=ROOT / "tests") as source_dir, \
                tempfile.TemporaryDirectory() as proposal_dir, \
                tempfile.TemporaryDirectory() as snapshot_dir:
            source = Path(source_dir) / "stale_target.py"
            source.write_text("value = 3\n", encoding="utf-8")
            prop = fixer.Proposal(
                id="fedcba9876543210",
                path=source.relative_to(ROOT).as_posix(),
                kind="test_repair",
                reason="test only",
                original_sha=fixer._hash(original),
                patch_kind="replace_file",
                patch_payload={"new_content": "value = 2\n"},
                created_at=1.0,
            )
            with ExitStack() as stack:
                stack.enter_context(patch.object(fixer, "PROPOSALS_DIR", Path(proposal_dir)))
                stack.enter_context(patch.object(applier, "SNAPSHOTS_DIR", Path(snapshot_dir)))
                fixer.write_proposal(prop)

                ok, message = applier.apply_proposal(prop.id)

            self.assertFalse(ok)
            self.assertIn("source changed", message)
            self.assertEqual(source.read_text(encoding="utf-8"), "value = 3\n")


if __name__ == "__main__":
    unittest.main()
