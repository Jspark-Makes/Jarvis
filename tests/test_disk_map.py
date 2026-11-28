"""Tests for cached disk queries, path validation, and confirmation gates."""

from __future__ import annotations

import tempfile
import json
import unittest
from pathlib import Path
from unittest.mock import patch

from actions import disk_map
from core import disk_index


class DiskMapTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.cache = tempfile.TemporaryDirectory()
        self.index_dir_patch = patch.object(
            disk_index, "INDEX_DIR", Path(self.cache.name)
        )
        self.index_dir_patch.start()
        (self.root / "a.py").write_bytes(b"python")
        (self.root / "b.txt").write_bytes(b"text data")
        (self.root / "c.mp4").write_bytes(b"video bytes")
        disk_index.save_cache(str(self.root), disk_index.scan(str(self.root)))

    def tearDown(self):
        self.index_dir_patch.stop()
        self.temp.cleanup()
        self.cache.cleanup()

    def test_largest_returns_top_n(self):
        rows = disk_map.largest(str(self.root), n=2)
        self.assertEqual(len(rows), 2)
        self.assertGreaterEqual(rows[0]["size"], rows[1]["size"])

    def test_by_type_groups_cached_files(self):
        result = disk_map.by_type(str(self.root))
        self.assertEqual(
            {ext for ext in result if ext in {"py", "txt", "mp4"}},
            {"py", "txt", "mp4"},
        )
        self.assertEqual(sum(row["count"] for row in result.values()), 3)

    def test_find_uses_case_insensitive_glob(self):
        result = disk_map.find(str(self.root), pattern="*.PY")
        self.assertEqual([row["name"] for row in result], ["a.py"])

    def test_summary_has_capacity_and_index_fields(self):
        result = disk_map.summary(str(self.root))
        self.assertTrue({
            "drive", "size", "n_files", "n_dirs", "total", "free",
            "pct_used", "scanned_at", "partial",
        }.issubset(result))
        self.assertEqual(result["n_files"], 3)

    def test_clean_refuses_arbitrary_user_path(self):
        with patch.object(disk_map.confirm, "request") as request:
            result = disk_map.clean("/etc")
        self.assertTrue(result.startswith("error:"))
        request.assert_not_called()

    def test_clean_requires_hud_confirmation(self):
        with patch.object(disk_map.confirm, "request", return_value="pending") as request:
            result = disk_map.clean("temp")
        self.assertEqual(result, "pending")
        self.assertEqual(request.call_args.args[0], "disk_clean_temp")
        self.assertTrue(callable(request.call_args.args[3]))

    def test_clean_only_deletes_after_confirm_and_registers_irreversible(self):
        target = self.root / "safe-temp"
        target.mkdir()
        item = target / "temporary.txt"
        item.write_text("temporary", encoding="utf-8")
        callback = {}
        with patch.object(disk_map, "_clean_paths", return_value=[target]), \
                patch("core.undo.register_irreversible") as register, \
                patch.object(
                    disk_map.confirm, "request",
                    side_effect=lambda key, title, detail, run: callback.setdefault("run", run) or "pending",
                ):
            disk_map.clean("temp")
            self.assertTrue(item.exists())
            result = callback["run"]()
        self.assertFalse(item.exists())
        self.assertTrue(result.startswith("Removed 1"))
        register.assert_called_once_with("disk cleanup: temp")

    def test_reveal_rejects_parent_path_segments(self):
        result = disk_map.reveal(str(self.root / ".." / "outside"))
        self.assertTrue(result.startswith("error:"))

    def test_public_query_errors_are_return_values(self):
        invalid = str(self.root / "missing")
        self.assertIsInstance(disk_map.largest(invalid), dict)
        self.assertIsInstance(disk_map.by_type(invalid), dict)
        self.assertIsInstance(disk_map.summary(invalid), dict)
        self.assertIsInstance(disk_map.find(invalid), dict)

    def test_panel_payload_contains_every_visual_section(self):
        payload = disk_map.build_panel_payload(
            disk_index._read_cache(str(self.root))[0],
            str(self.root),
        )
        self.assertTrue({
            "drive", "total", "capacity", "free", "files", "dirs",
            "partial", "scanned_at", "nodes", "types", "largest",
        }.issubset(payload))
        self.assertEqual(len(payload["largest"]), 3)
        self.assertEqual(len(payload["types"]), 3)

    def test_treemap_retains_space_from_omitted_small_entries(self):
        children = [
            disk_index.Node(name=f"{index}.bin", path=str(self.root / f"{index}.bin"),
                            size=1)
            for index in range(85)
        ]
        visible = disk_map._treemap_nodes(children)
        self.assertEqual(sum(row["size"] for row in visible), 85)
        self.assertEqual(visible[-1]["name"], "Other items (5)")

    def test_panel_open_does_not_overwrite_fast_refresh_with_stale_tree(self):
        old = disk_index.Node(name=self.root.name, path=str(self.root), is_dir=True,
                              size=1, n_files=1)
        new = disk_index.Node(name=self.root.name, path=str(self.root), is_dir=True,
                              size=9, n_files=1)
        disk_index.save_cache(str(self.root), old)

        class FakePlayer:
            def __init__(self):
                self.scripts = []

            def show_panel(self, view):
                self.view = view

            def eval_js(self, script):
                self.scripts.append(script)

        player = FakePlayer()

        def finish_immediately(drive, *, max_age_s, on_refresh):
            disk_index.save_cache(drive, new)
            on_refresh(new)
            return old

        with patch.object(disk_index, "load_or_scan", side_effect=finish_immediately):
            disk_map._push_panel(str(self.root), player, force_scan=True)
        payload = json.loads(player.scripts[-1].split("window.pySetDiskMap(", 1)[1][:-2])
        self.assertEqual(payload["total"], 9)
        self.assertFalse(payload["refreshing"])


if __name__ == "__main__":
    unittest.main()
