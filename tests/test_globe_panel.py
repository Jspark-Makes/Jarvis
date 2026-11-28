from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from actions.globe_manager import globe_manager
from core.data import earth_texture


ROOT = Path(__file__).resolve().parent.parent
HUD = ROOT / "web_ui" / "index.html"


class GlobePanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = HUD.read_text(encoding="utf-8")

    def test_classic_globe_is_responsive_and_route_only(self):
        self.assertIn("new ResizeObserver(resizeQuakeCanvas)", self.source)
        self.assertIn("const r = Math.min(W, H) * 0.48 * _quake.zoom;", self.source)
        start = self.source.index("  function quakeDrawArcs(")
        end = self.source.index("\n  function quakeFrame()", start)
        drawing = self.source[start:end]
        self.assertIn("globeGreatCirclePoint", drawing)
        self.assertNotIn("ctx.arc(", drawing)
        frame_start = self.source.index("  function quakeFrame()")
        frame_end = self.source.index("\n  function drawGraticuleGlobe", frame_start)
        frame = self.source[frame_start:frame_end]
        self.assertIn("quakeDrawArcs(ctx, cx, cy, r)", frame)
        self.assertNotIn("_quake.events", frame)
        self.assertNotIn("quakeDrawCities", frame)

    def test_route_open_focuses_globe_before_applying_route(self):
        start = self.source.index("  window.pyShowQuakeArcs = function(arcs)")
        body = self.source[start:self.source.index("\n  };", start)]
        self.assertLess(body.index("activateView('quakes')"), body.index("quakeSetArcs(arcs)"))
        self.assertIn("focusClassicRoute();", self.source)

    def test_panel_can_hide_quake_layers_and_recreate_canvas_on_reopen(self):
        self.assertIn("[hidden]{display:none!important;}", self.source)
        self.assertIn("if(!canvas || _quake.canvas === canvas) return;", self.source)
        self.assertIn("if(activeView === 'quakes' && view !== 'quakes')", self.source)
        self.assertIn("window.pyZoomGlobe(1)", self.source)
        self.assertIn("window.pyFlyGlobe = function", self.source)

    def test_zoom_action_focuses_known_location(self):
        player = Mock()
        result = globe_manager(
            {"action": "zoom", "place": "Tokyo", "height": 1200000},
            player=player,
        )
        player.show_panel.assert_called_once_with("quakes")
        player.eval_js.assert_called_once()
        self.assertIn("35.6762", player.eval_js.call_args.args[0])
        self.assertIn("139.6503", player.eval_js.call_args.args[0])
        self.assertIn("1200000.0", player.eval_js.call_args.args[0])
        self.assertIn("Tokyo", result)

    def test_zoom_rejects_unknown_place_without_faking_success(self):
        player = Mock()
        result = globe_manager({"action": "zoom", "place": "Atlantis"}, player=player)
        self.assertIn("don't have coordinates", result)
        player.eval_js.assert_not_called()

    def test_clear_action_clears_route_overlay(self):
        player = Mock()
        result = globe_manager({"action": "clear"}, player=player)
        player.eval_js.assert_called_once_with(
            "window.pyGlobeClearArcs && window.pyGlobeClearArcs();"
        )
        self.assertIn("route overlays", result)

    def test_failed_maptiler_tiles_fall_back_to_public_satellite_image(self):
        class FakeImage:
            @staticmethod
            def save(buffer, format, **_):
                buffer.write(b"fake satellite PNG")

        with tempfile.TemporaryDirectory() as temp:
            cache = Path(temp) / "earth.png"
            with (
                patch.object(earth_texture, "_CACHE", cache),
                patch.object(earth_texture, "_fetch_mosaic", return_value=None),
                patch.object(earth_texture, "_fetch_esri_world", return_value=FakeImage()) as fallback,
            ):
                data = earth_texture.build_texture("unavailable-key", force=True)
        self.assertEqual(data, b"fake satellite PNG")
        fallback.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
