"""Tests for jarvis/core/registry.py — the capability ledger parser.

The ledger is the one place status is decided, so these tests guard three
things that would otherwise go wrong silently:

  1. the counts match the product brief (41 core + 31 remaining plugins);
  2. a malformed row is REPORTED, not silently dropped (a dropped row would
     make a capability vanish from the UI with no error);
  3. "Implemented" cannot be claimed for a plugin file that does not exist.
"""
from __future__ import annotations

import unittest

from jarvis.core import registry

HEADER = """# Ledger

| Status | Meaning |
|---|---|
| **Tested** | covers it |
"""


def _core_rows(count: int, status: str = "Implemented") -> str:
    return "\n".join(
        f"| C{i} | Capability {i} | {status} | somewhere | note |" for i in range(1, count + 1)
    )


def _plugin_rows(count: int, status: str = "Implemented") -> str:
    return "\n".join(f"| P{i} | plugin_{i} | {status} | note |" for i in range(1, count + 1))


class ParseTests(unittest.TestCase):
    def test_parses_the_real_ledger_with_no_problems(self):
        ledger = registry.load()
        self.assertEqual(ledger.problems, [], ledger.problems)
        self.assertEqual(len(ledger.core()), registry.EXPECTED_CORE)
        self.assertEqual(len(ledger.plugins()), registry.EXPECTED_PLUGINS)
        self.assertEqual(len(ledger.capabilities), 72)

    def test_ids_are_sequential(self):
        ledger = registry.load()
        self.assertEqual([c.id for c in ledger.core()],
                         [f"C{i}" for i in range(1, 42)])
        self.assertEqual([c.id for c in ledger.plugins()],
                         [f"P{i}" for i in range(1, 32)])

    def test_every_status_is_in_the_vocabulary(self):
        ledger = registry.load()
        for cap in ledger.capabilities:
            with self.subTest(cap=cap.id):
                self.assertIn(cap.status, registry.STATUSES)

    def test_phase_suffix_is_stripped_from_status(self):
        text = HEADER + "\n| C1 | Thing | Implemented (Phase 0) | x | y |\n"
        ledger = registry.parse(text)
        self.assertEqual(ledger.capabilities[0].status, "Implemented")

    def test_missing_row_is_reported_not_ignored(self):
        text = HEADER + "\n" + _core_rows(40) + "\n" + _plugin_rows(31) + "\n"
        ledger = registry.parse(text)
        ledger.problems = registry.validate(ledger, check_plugins=False)
        self.assertTrue(any("C41" in p for p in ledger.problems), ledger.problems)

    def test_duplicate_name_is_reported(self):
        core = _core_rows(41).replace("| Capability 3 |", "| Capability 2 |")
        text = HEADER + "\n" + core + "\n" + _plugin_rows(31) + "\n"
        ledger = registry.parse(text)
        problems = registry.validate(ledger, check_plugins=False)
        self.assertTrue(any("duplicates" in p for p in problems), problems)

    def test_unknown_status_is_reported(self):
        text = HEADER + "\n" + _core_rows(41, status="Probably") + "\n" + _plugin_rows(31) + "\n"
        ledger = registry.parse(text)
        problems = registry.validate(ledger, check_plugins=False)
        self.assertTrue(any("unknown status" in p for p in problems), problems)


class RealityCrossCheckTests(unittest.TestCase):
    def test_working_plugin_must_exist_on_disk(self):
        text = HEADER + "\n" + _core_rows(41) + "\n" + _plugin_rows(31) + "\n"
        ledger = registry.parse(text)
        problems = registry.validate(ledger, plugins_dir=registry.PLUGINS_DIR)
        # plugin_1..plugin_33 are not real files, so each working claim is stale.
        stale = [p for p in problems if "does not exist" in p]
        self.assertEqual(len(stale), 31, problems[:3])

    def test_planned_rows_are_not_cross_checked(self):
        text = HEADER + "\n" + _core_rows(41) + "\n" + _plugin_rows(31, status="Planned") + "\n"
        ledger = registry.parse(text)
        problems = registry.validate(ledger, plugins_dir=registry.PLUGINS_DIR)
        self.assertFalse(any("does not exist" in p for p in problems), problems)


class SummaryTests(unittest.TestCase):
    def test_summary_counts_add_up(self):
        ledger = registry.load()
        summary = ledger.summary()
        self.assertEqual(summary["total"], 72)
        self.assertEqual(sum(summary["counts"].values()), 72)
        self.assertGreaterEqual(summary["working"], summary["counts"]["Tested"])
        self.assertTrue(0 <= summary["percent"] <= 100)

    def test_payload_is_json_safe(self):
        import json
        payload = registry.cached().as_payload()
        json.dumps(payload)                       # must not raise
        self.assertIn("summary", payload)
        self.assertIn("capabilities", payload)
        self.assertEqual(len(payload["capabilities"]), 72)

    def test_status_line_reads_like_a_sentence(self):
        line = registry.status_line()
        self.assertIn("72 capabilities", line)
        self.assertIn("%", line)


if __name__ == "__main__":
    unittest.main()
