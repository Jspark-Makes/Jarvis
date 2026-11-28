"""HUD regression tests for the web-based Disk Map panel."""

from __future__ import annotations

import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HUD = ROOT / "web_ui" / "index.html"


class DiskMapPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = HUD.read_text(encoding="utf-8")

    def test_panel_displays_all_disk_map_sections(self):
        required = (
            'id="diskTileUsed"', 'id="diskTileFiles"', 'id="diskTileFolders"',
            'id="diskTileFree"', 'id="diskTreemap"', 'id="diskGauge"',
            'id="diskTypes"', 'id="diskLargest"', 'id="diskFooter"',
            'id="diskBreadcrumb"', 'id="diskScanState"',
        )
        for marker in required:
            with self.subTest(marker=marker):
                self.assertIn(marker, self.source)

    def test_folder_drilldown_and_scan_status_are_wired(self):
        self.assertIn("sendPy('diskOpenFolder'", self.source)
        self.assertIn("SCAN IN PROGRESS · PARTIAL DATA", self.source)
        self.assertIn("window.pySetDiskMap = function(data)", self.source)

    @unittest.skipUnless(shutil.which("node"), "Node.js is required for JS geometry test")
    def test_squarify_tiles_fill_canvas_box(self):
        start = self.source.index("  function squarify(sizes, x, y, w, h){")
        end = self.source.index("  let _diskData = null;", start)
        functions = self.source[start:end]
        script = functions + """
const rects = squarify([1, 1, 1, 1], 0, 0, 100, 100);
const area = rects.reduce((sum, rect) => sum + rect[2] * rect[3], 0);
const bounds = [
  Math.min(...rects.map(r => r[0])),
  Math.min(...rects.map(r => r[1])),
  Math.max(...rects.map(r => r[0] + r[2])),
  Math.max(...rects.map(r => r[1] + r[3]))
];
process.stdout.write(JSON.stringify({area, bounds, rects}));
"""
        result = subprocess.run(
            ["node", "-e", script], capture_output=True, text=True, timeout=10,
            check=True,
        )
        import json
        geometry = json.loads(result.stdout)
        self.assertAlmostEqual(geometry["area"], 10000, delta=10)
        self.assertEqual(geometry["bounds"], [0, 0, 100, 100])
        self.assertTrue(all(rect[2] > 0 and rect[3] > 0 for rect in geometry["rects"]))
        self.assertTrue(all(max(rect[2] / rect[3], rect[3] / rect[2]) <= 5
                            for rect in geometry["rects"]))


if __name__ == "__main__":
    unittest.main()
