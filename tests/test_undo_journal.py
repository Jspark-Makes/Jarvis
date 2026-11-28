"""Tests for core/undo.py on top of the journal.

Covers the three things the old in-memory stack could not do:
  1. undo a file operation recorded in an EARLIER session (data, not a closure);
  2. reverse a multi-file group as one operation;
  3. report honestly when it cannot reverse something.
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import journal, undo


class UndoTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.dir = Path(self.temp.name)
        patcher = patch.object(journal, "JOURNAL_DIR", self.dir / "journal")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.temp.cleanup)
        undo.clear()
        self.addCleanup(undo.clear)
        self.addCleanup(lambda: setattr(journal, "_active_group", None))

    # ── Closure path (existing callers) ─────────────────────────────────────

    def test_closure_is_reversed_in_this_session(self):
        state = {"volume": 80}
        undo.push_undo("volume → 30", lambda: state.update(volume=30) or "")
        self.assertTrue(undo.can_undo())
        undo.undo_last()
        self.assertEqual(state["volume"], 30)
        self.assertFalse(undo.can_undo())

    def test_labels_are_listed_most_recent_first(self):
        undo.push_undo("first", lambda: "")
        undo.push_undo("second", lambda: "")
        self.assertEqual(undo.history(), ["second", "first"])
        self.assertEqual(undo.peek(), "second")

    def test_nothing_to_undo_is_a_sentence_not_an_error(self):
        message = undo.undo_last()
        self.assertIn("nothing to undo", message.lower())

    def test_an_entry_is_consumed_even_if_reversal_fails(self):
        def boom():
            raise RuntimeError("nope")
        undo.push_undo("explodes", boom)
        first = undo.undo_last()
        self.assertIn("Could not undo", first)
        self.assertFalse(undo.can_undo())          # not retried forever

    # ── Durable path (new in Phase 2) ───────────────────────────────────────

    def test_file_move_is_reversible_from_recorded_data_only(self):
        src = self.dir / "report.pdf"
        dst = self.dir / "Documents" / "report.pdf"
        dst.parent.mkdir()
        dst.write_text("content", encoding="utf-8")

        # No closure: this is what a record written by a PREVIOUS session holds.
        undo.push_undo(f"moved {src.name} to Documents", None,
                       kind="file_move", undo={"src": str(src), "dst": str(dst)})

        result = undo.undo_last()

        self.assertTrue(src.exists(), result)
        self.assertFalse(dst.exists())
        self.assertEqual(src.read_text(encoding="utf-8"), "content")

    def test_file_move_refuses_to_overwrite_an_existing_file(self):
        src = self.dir / "a.txt"
        dst = self.dir / "b.txt"
        src.write_text("original", encoding="utf-8")
        dst.write_text("moved", encoding="utf-8")
        undo.push_undo("move", None, kind="file_move", undo={"src": str(src), "dst": str(dst)})
        result = undo.undo_last()
        self.assertIn("already exists", result)
        self.assertEqual(src.read_text(encoding="utf-8"), "original")

    def test_file_write_that_created_a_file_is_undone_by_deleting_it(self):
        path = self.dir / "new.txt"
        path.write_text("hello", encoding="utf-8")
        undo.push_undo("created new.txt", None, kind="file_write",
                       undo={"path": str(path), "existed": False})
        undo.undo_last()
        self.assertFalse(path.exists())

    def test_file_write_that_overwrote_is_undone_by_restoring_content(self):
        path = self.dir / "existing.txt"
        path.write_text("new contents", encoding="utf-8")
        undo.push_undo("wrote existing.txt", None, kind="file_write",
                       undo={"path": str(path), "existed": True, "previous": "old contents"})
        undo.undo_last()
        self.assertEqual(path.read_text(encoding="utf-8"), "old contents")

    def test_unknown_kind_without_a_closure_is_reported_not_faked(self):
        undo.push_undo("something exotic", None, kind="mystery")
        result = undo.undo_last()
        self.assertIn("could not undo", result.lower())

    # ── Group reversal ──────────────────────────────────────────────────────

    def test_a_group_reverses_as_one_operation(self):
        folder = self.dir / "organized"
        folder.mkdir()
        moves = []
        for index in range(5):
            original = self.dir / f"file{index}.txt"
            moved_to = folder / f"file{index}.txt"
            moved_to.write_text(str(index), encoding="utf-8")
            moves.append((original, moved_to))

        with journal.group("organize desktop"):
            for original, moved_to in moves:
                undo.push_undo(f"moved {original.name}", None, kind="file_move",
                               undo={"src": str(original), "dst": str(moved_to)})

        result = undo.undo_group()

        self.assertEqual(sum(1 for original, _ in moves if original.exists()), 5, result)
        self.assertIn("Undone", result)
        self.assertEqual(undo.history(), [])

    def test_group_reports_partial_success(self):
        with journal.group("mixed"):
            undo.push_undo("fine", lambda: "")
            undo.push_undo("broken", lambda: (_ for _ in ()).throw(RuntimeError("kaput")))
        result = undo.undo_group()
        self.assertIn("1 of 2", result)
        self.assertIn("kaput", result)

    def test_desktop_organise_replays_after_a_restart(self):
        """The scenario this phase exists for: organised, closed the app, reopened.

        No closure survives. The journal holds the move list, so undo still
        works — and puts every file back.
        """
        desktop = self.dir / "Desktop"
        images = desktop / "Images"
        images.mkdir(parents=True)
        originals, moves = [], []
        for name in ("a.png", "b.jpg", "c.gif"):
            originals.append(desktop / name)
            moves.append([str(desktop / name), str(images / name)])
            (images / name).write_text("data", encoding="utf-8")

        undo.push_undo("organized the desktop (3 files)", None,
                       kind="file_move_many", undo={"moves": moves})
        entries = [e for e in journal.read(include_undone=False)
                   if "organized" in e.label]
        self.assertTrue(entries, "the organise must survive in the journal")

        # Simulate a restart: this process's undo stack is gone, and "undo"
        # correctly reports that THIS session has nothing to take back.
        undo.simulate_restart(for_tests_only=True)
        self.assertFalse(undo.can_undo(), "a new session has nothing to undo")

        # ...but the earlier change is still on record and reverses explicitly,
        # which is what the Undo panel's history offers.
        result = undo.undo_last(entry_id=entries[0].id)

        self.assertTrue(all(path.exists() for path in originals), result)
        self.assertFalse(any((images / path.name).exists() for path in originals))
        self.assertFalse(images.exists(), "the emptied folder should be tidied away")

    def test_irreversible_is_recorded_but_never_offered_for_undo(self):
        undo.register_irreversible("shut the machine down")
        self.assertFalse(undo.can_undo())
        stats = undo.stats()
        self.assertEqual(stats["irreversible"], 1)

    def test_history_entries_mark_what_can_be_replayed(self):
        undo.push_undo("closure", lambda: "")
        entries = undo.history_entries()
        self.assertTrue(entries[0]["replayable"])
        self.assertEqual(entries[0]["label"], "closure")

    def test_clear_forgets_closures_but_keeps_the_record_reversible(self):
        """`clear()` drops the fast in-memory path, not the history.

        A custom-kind entry with no closure genuinely cannot be replayed, and
        undo_last() says so rather than pretending. What must NOT happen is the
        record vanishing: that is the durability this module exists for.
        """
        undo.push_undo("session change", lambda: "")
        undo.clear()
        self.assertTrue(undo.can_undo(), "the entry is still on record")
        self.assertGreaterEqual(journal.stats()["entries"], 1)
        self.assertIn("could not undo", undo.undo_last().lower())


if __name__ == "__main__":
    unittest.main()
