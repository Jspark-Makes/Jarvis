"""Regression tests for the disk scanner and its atomic per-drive cache."""

from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from core import disk_index


class DiskIndexTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.cache = tempfile.TemporaryDirectory()
        self.cache_path = Path(self.cache.name)
        self.index_dir_patch = patch.object(disk_index, "INDEX_DIR", self.cache_path)
        self.index_dir_patch.start()

    def tearDown(self):
        self.index_dir_patch.stop()
        self.temp.cleanup()
        self.cache.cleanup()

    def test_scan_empty_directory(self):
        node = disk_index.scan(str(self.root))
        self.assertEqual((node.n_files, node.n_dirs, node.size), (0, 0, 0))

    def test_scan_nested_counts_and_bytes(self):
        nested = self.root / "a" / "b"
        nested.mkdir(parents=True)
        (nested / "c.txt").write_bytes(b"hello")
        node = disk_index.scan(str(self.root))
        self.assertEqual((node.size, node.n_files, node.n_dirs), (5, 1, 2))

    def test_scan_excludes_system_files_and_directories(self):
        (self.root / "pagefile.sys").write_bytes(b"ignored")
        excluded = self.root / "$Recycle.Bin"
        excluded.mkdir()
        (excluded / "file.bin").write_bytes(b"ignored")
        node = disk_index.scan(str(self.root))
        self.assertEqual(node.size, 0)
        self.assertEqual(node.n_files, 0)
        self.assertEqual(node.children, [])

    @unittest.skipUnless(hasattr(os, "link"), "Hard links are unavailable")
    def test_hardlink_is_counted_once(self):
        original = self.root / "original.bin"
        link = self.root / "linked.bin"
        original.write_bytes(b"123456")
        try:
            os.link(original, link)
        except OSError as exc:
            self.skipTest(f"Cannot create hard link on this filesystem: {exc}")
        node = disk_index.scan(str(self.root))
        self.assertEqual(node.n_files, 1)
        self.assertEqual(node.size, 6)

    def test_cancel_returns_consistent_partial_tree(self):
        (self.root / "one.txt").write_bytes(b"one")
        cancel = threading.Event()
        cancel.set()
        node = disk_index.scan(str(self.root), cancel=cancel)
        self.assertTrue(node.partial)
        self.assertEqual((node.n_files, node.size), (0, 0))

    def test_missing_root_raises_clear_error(self):
        with self.assertRaisesRegex(FileNotFoundError, "does not exist"):
            disk_index.scan(str(self.root / "missing"))

    @unittest.skipUnless(os.name == "nt", "Windows drive notation is platform-specific")
    def test_drive_letter_without_trailing_slash_resolves_to_drive_root(self):
        for value in ("C:", "c:", "C:/", "c:\\"):
            with self.subTest(value=value):
                self.assertEqual(
                    disk_index._drive_root(value),
                    Path("C:\\").resolve(),
                )

    def test_cache_roundtrip(self):
        (self.root / "one.txt").write_bytes(b"abc")
        node = disk_index.scan(str(self.root))
        cache = disk_index.save_cache(str(self.root), node)
        payload = json.loads(cache.read_text(encoding="utf-8"))
        self.assertEqual(payload["version"], 1)
        self.assertEqual(payload["root"], node.to_dict())

    def test_corrupt_cache_is_removed(self):
        path = disk_index.cache_path(str(self.root))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{broken", encoding="utf-8")
        self.assertIsNone(disk_index._read_cache(str(self.root)))
        self.assertFalse(path.exists())

    def test_atomic_write_failure_does_not_leave_partial_cache(self):
        (self.root / "one.txt").write_bytes(b"abc")
        node = disk_index.scan(str(self.root))
        path = disk_index.cache_path(str(self.root))
        with patch.object(disk_index.os, "replace", side_effect=OSError("simulated failure")):
            with self.assertRaises(OSError):
                disk_index.save_cache(str(self.root), node)
        self.assertFalse(path.exists())
        self.assertFalse(path.with_name(path.name + ".tmp").exists())

    def test_progress_callback_fires_each_5000_files(self):
        for index in range(5000):
            (self.root / f"{index:05}.txt").touch()
        calls = []
        node = disk_index.scan(
            str(self.root),
            progress_cb=lambda current, files, size: calls.append((current, files, size)),
        )
        self.assertEqual(node.n_files, 5000)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][1], 5000)

    def test_stale_cache_returns_and_refreshes_in_background(self):
        (self.root / "one.txt").write_bytes(b"abc")
        node = disk_index.scan(str(self.root))
        disk_index.save_cache(str(self.root), node)
        callbacks = []
        cached = disk_index.load_or_scan(
            str(self.root), max_age_s=0, on_refresh=callbacks.append
        )
        self.assertEqual(cached.size, 3)
        key = str(disk_index.cache_path(str(self.root)).resolve())
        # The worker unregisters itself from _refreshes when it finishes, and a
        # temp folder scans fast enough that it may already be gone by the time
        # this line runs. Treat "already absent" as "already finished" instead
        # of raising KeyError; otherwise the test fails at random on a fast disk.
        worker = disk_index._refreshes.get(key)
        if worker is not None:
            worker.join(timeout=10)
            self.assertFalse(worker.is_alive())
        self.assertEqual(len(callbacks), 1)
        self.assertEqual(callbacks[0].size, 3)


if __name__ == "__main__":
    unittest.main()
