"""Qt-free tests for the accent palette used by the desktop interface."""
from __future__ import annotations

import json
import unittest

from jarvis.ui import theme


class ThemeTests(unittest.TestCase):
    def test_default_accent_is_valid(self):
        self.assertTrue(theme.is_hex(theme.DEFAULT_ACCENT))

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
        self.assertEqual(theme.palette("#ffe14d").ink, "#05070a")
        self.assertEqual(theme.palette("#102030").ink, "#f2f8f8")

    def test_css_vars_cover_every_token_the_ui_uses(self):
        css = theme.palette("#b08cff").css_vars()
        for name in ("--cyan", "--cyan-glow", "--cyan-dim", "--accent-ink",
                     "--accent-panel", "--accent-rgb"):
            self.assertIn(name, css)
        self.assertEqual(css["--accent-rgb"], "176, 140, 255")

    def test_presets_are_valid_and_json_safe(self):
        payload = theme.presets_payload()
        json.dumps(payload)
        self.assertTrue(all("hue" in row for row in payload))
        self.assertTrue(all(theme.is_hex(colour) for colour, _label in theme.PRESETS.values()))


if __name__ == "__main__":
    unittest.main()
