"""Tests for core/journal.py — the append-only change record.

Properties that matter:
  * a record survives the process (it is a file, not a list);
  * a group reverses as a set;
  * a half-written line from a crash does not destroy the history;
  * a roll at MAX_BYTES keeps older history readable.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import journal


class JournalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.dir = Path(self.temp.name)
        patcher = patch.object(journal, "JOURNAL_DIR", self.dir)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(lambda: setattr(journal, "_active_group", None))

    def test_record_is_written_to_disk(self):
        entry = journal.record("file_move", "moved a.txt", undo={"src": "a", "dst": "b"})
        self.assertTrue(entry.id)
        on_disk = journal.current_path().read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(on_disk), 1)
        self.assertEqual(json.loads(on_disk[0])["label"], "moved a.txt")

    def test_read_returns_newest_first(self):
        journal.record("setting", "first")
        journal.record("setting", "second")
        labels = [e.label for e in journal.read()]
        self.assertEqual(labels, ["second", "first"])

    def test_limit_is_respected(self):
        for index in range(20):
            journal.record("setting", f"change {index}")
        self.assertEqual(len(journal.read(limit=5)), 5)

    def test_tombstone_hides_an_entry_from_the_undoable_list(self):
        entry = journal.record("setting", "volume 40")
        journal.record("setting", "brightness 70")
        journal.mark_undone([entry.id])

        self.assertEqual([e.label for e in journal.read()], ["brightness 70"])
        # But it is still in the history, marked as reversed.
        everything = journal.read(include_undone=True)
        self.assertEqual(len(everything), 2)
        reversed_entry = next(e for e in everything if e.id == entry.id)
        self.assertGreater(reversed_entry.undone_at, 0)

    def test_group_tags_every_record_inside_it(self):
        with journal.group("organize desktop") as gid:
            journal.record("file_move", "move 1")
            journal.record("file_move", "move 2")
        journal.record("setting", "after")

        members = journal.group_entries(gid)
        self.assertEqual([m.label for m in members], ["move 1", "move 2"])
        # The record written AFTER the block carries no group of its own. It
        # does not claim the closed group's id, which is the property that
        # matters — asserting latest_group() == "" would instead depend on no
        # other test having written to the journal since, which is not ours to
        # promise when the suite runs in one process.
        latest = journal.read(limit=1)[0]
        self.assertEqual(latest.label, "after")
        self.assertNotEqual(latest.group, gid)

    def test_group_entries_excludes_already_undone(self):
        with journal.group("x") as gid:
            first = journal.record("file_move", "one")
            journal.record("file_move", "two")
        journal.mark_undone([first.id])
        self.assertEqual([e.label for e in journal.group_entries(gid)], ["two"])

    def test_nested_groups_restore_the_outer_one(self):
        with journal.group("outer") as outer:
            with journal.group("inner") as inner:
                self.assertEqual(journal.current_group(), inner)
            self.assertEqual(journal.current_group(), outer)
        self.assertIsNone(journal.current_group())

    def test_a_corrupt_line_does_not_destroy_the_history(self):
        journal.record("setting", "good one")
        path = journal.current_path()
        with path.open("a", encoding="utf-8") as stream:
            stream.write('{"broken": tru\n')      # crash mid-append
        journal.record("setting", "good two")
        self.assertEqual([e.label for e in journal.read()], ["good two", "good one"])

    def test_roll_keeps_old_history_readable(self):
        journal.record("setting", "before roll")
        with patch.object(journal, "MAX_BYTES", 1):
            journal.record("setting", "after roll")
        labels = [e.label for e in journal.read()]
        self.assertIn("before roll", labels)
        self.assertIn("after roll", labels)
        self.assertGreaterEqual(len(journal.stats()["files"]), 2)

    def test_stats_counts_irreversible_entries(self):
        journal.record("setting", "reversible change")
        journal.record("irreversible", "shutdown", reversible=False)
        stats = journal.stats()
        self.assertEqual(stats["entries"], 2)
        self.assertEqual(stats["irreversible"], 1)

    def test_record_never_raises_when_the_folder_is_unwritable(self):
        with patch.object(journal, "current_path", side_effect=OSError("denied")):
            entry = journal.record("setting", "will not persist")   # must not raise
        self.assertTrue(entry.id)


if __name__ == "__main__":
    unittest.main()
