"""Tests for jarvis/ui/theme.py.

The palette is deliberately Qt-free, so the rules that make the HUD feel right -
what colour it derives, how it normalises a hex, how it contrasts - are proven
without opening a window.

The island_state tests that used to live here were removed with
jarvis/ui/island.py: that module was the old PyQt6 island, superseded by
jarvis/ui/nexus/island.py, and nothing imported it any more.
"""
from __future__ import annotations

import unittest

from jarvis.ui import theme


class ThemeTests(unittest.TestCase):
    def test_default_is_nexus_cyan(self):
        # Case is presentation; compare the normalised value.
        self.assertEqual(theme.normalise(theme.DEFAULT_ACCENT), "#26e0d6")

    def test_hex_normalisation(self):
        self.assertEqual(theme.normalise("#ABC"), "#aabbcc")
        self.assertEqual(theme.normalise("26e0d6"), "#26e0d6")
        self.assertEqual(theme.normalise("not a colour"), theme.DEFAULT_ACCENT)

    def test_every_token_is_a_valid_hex(self):
        palette = theme.palette("#ff8800")
        for field in ("accent", "glow", "dim", "faint", "ink", "panel"):
            self.assertTrue(theme.is_hex(getattr(palette, field)), field)

    def test_hue_round_trips(self):
        for hue in (0, 60, 140, 200, 300, 359):
            colour = theme.from_hsl(hue, 0.65, 0.55)
            self.assertAlmostEqual(theme.hue_of(colour), hue, delta=3.0)

    def test_glow_is_lighter_and_dim_is_darker(self):
        base = "#26e0d6"
        palette = theme.palette(base)
        self.assertGreater(theme.lightness_of(palette.glow), theme.lightness_of(base))
        self.assertLess(theme.lightness_of(palette.dim), theme.lightness_of(base))

    def test_ink_contrasts_with_the_accent(self):
        light = theme.palette("#ffe14d").ink
        dark = theme.palette("#102030").ink
        self.assertEqual(light, "#05070a")
        self.assertEqual(dark, "#f2f8f8")

    def test_css_vars_cover_every_token_the_hud_uses(self):
        css = theme.palette("#b08cff").css_vars()
        for name in ("--cyan", "--cyan-glow", "--cyan-dim", "--accent-ink",
                     "--accent-panel", "--accent-rgb"):
            self.assertIn(name, css)
        self.assertEqual(css["--accent-rgb"], "176, 140, 255")

    def test_presets_include_the_five_old_hud_presets(self):
        self.assertEqual(len(theme.PRESETS), 6)
        colours = {colour for colour, _label in theme.PRESETS.values()}
        self.assertIn("#FFB347", colours)      # gold
        self.assertIn("#FF4A5A", colours)      # crimson (was red)

    def test_preset_payload_sorts_nothing_and_is_json_safe(self):
        import json
        payload = theme.presets_payload()
        json.dumps(payload)
        self.assertTrue(all("hue" in row for row in payload))


if __name__ == "__main__":
    unittest.main()
