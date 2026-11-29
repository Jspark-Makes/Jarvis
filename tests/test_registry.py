"""Tests for jarvis/core/registry.py — the capability ledger.

`tests/test_capability_registry.py` owns the PARSER (how a markdown row becomes
a Capability, and how a malformed row is reported). This file owns the other
half: that the SHIPPED ledger is sound, that the on-disk plugin cross-check
catches a missing file, and that the aggregate/payload shape the Settings panel
consumes is stable.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from jarvis.core import registry

ROOT = Path(__file__).resolve().parent.parent
DOC = ROOT / "CAPABILITIES.md"


class ShippedLedgerTests(unittest.TestCase):
    def test_the_real_ledger_has_no_problems(self):
        self.assertEqual(registry.cached().problems, [])

    def test_counts_match_the_product_spec(self):
        ledger = registry.cached()
        self.assertEqual(len(ledger.core()), registry.EXPECTED_CORE)
        self.assertEqual(len(ledger.plugins()), registry.EXPECTED_PLUGINS)
        self.assertEqual(len(ledger.capabilities), registry.EXPECTED_TOTAL)

    def test_every_tested_row_cites_an_existing_test(self):
        for cap in registry.by_status("Tested"):
            self.assertIn("tests/", cap.notes, f"{cap.id} is Tested with no test citation")
            cited = cap.notes.split("tests/", 1)[1].split()[0].strip("`,.")
            self.assertTrue((ROOT / "tests" / cited).exists(),
                            f"{cap.id} cites tests/{cited}, which does not exist")


class PluginCrossCheckTests(unittest.TestCase):
    """An 'Implemented' plugin whose file vanished must be reported, not shown."""

    def _synthetic(self, plugin_name: str, status: str = "Implemented") -> registry.Ledger:
        rows = "\n".join(
            f"| C{i} | Capability {i} | Implemented | src.py | |" for i in range(1, 42)
        )
        plugin_rows = "\n".join(
            f"| P{i} | {plugin_name if i == 1 else f'plugin_{i}'} | "
            f"{status if i == 1 else 'Planned'} | note | |"
            for i in range(1, 34)
        )
        return registry.parse("\n".join(rows.splitlines() + plugin_rows.splitlines()))

    def test_working_plugin_missing_from_disk_is_reported(self):
        with tempfile.TemporaryDirectory() as folder:
            problems = registry.validate(self._synthetic("ghost_plugin"), plugins_dir=Path(folder))
        stale = [p for p in problems if "does not exist" in p]
        self.assertEqual(len(stale), 1, problems)
        self.assertIn("ghost_plugin", stale[0])

    def test_present_plugin_is_not_reported(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "real_plugin.py").write_text("", encoding="utf-8")
            problems = registry.validate(self._synthetic("real_plugin"), plugins_dir=Path(folder))
        self.assertFalse([p for p in problems if "does not exist" in p], problems)

    def test_planned_plugin_is_not_cross_checked(self):
        with tempfile.TemporaryDirectory() as folder:
            problems = registry.validate(self._synthetic("ghost_plugin", status="Planned"),
                                         plugins_dir=Path(folder))
        self.assertFalse([p for p in problems if "does not exist" in p], problems)


class CacheAndPayloadTests(unittest.TestCase):
    def test_cached_is_stable_until_invalidated(self):
        first = registry.cached()
        self.assertIs(registry.cached(), first)
        registry.invalidate()
        self.assertIsNot(registry.cached(), first)

    def test_summary_keys_and_arithmetic(self):
        summary = registry.cached().summary()
        for status in registry.STATUSES:
            self.assertIn(status, summary["counts"])
        self.assertEqual(sum(summary["counts"].values()), summary["total"])
        self.assertGreaterEqual(summary["working"], summary["counts"]["Tested"])
        self.assertTrue(0 <= summary["percent"] <= 100)

    def test_payload_shape_the_settings_panel_consumes(self):
        payload = registry.cached().as_payload()
        json.dumps(payload)
        self.assertIn("summary", payload)
        self.assertIn("capabilities", payload)
        self.assertEqual(len(payload["capabilities"]), registry.EXPECTED_TOTAL)
        item = payload["capabilities"][0]
        for key in ("id", "name", "status", "status_label", "where", "evidence", "notes"):
            self.assertIn(key, item)

    def test_status_line_reads_like_a_sentence(self):
        line = registry.status_line()
        self.assertIn(f"{registry.EXPECTED_TOTAL} capabilities", line)
        self.assertIn("%", line)


if __name__ == "__main__":
    unittest.main()
