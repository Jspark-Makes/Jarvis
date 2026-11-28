"""Regression tests for the Studying Mode HUD panel.

These are static checks on web_ui/index.html, in the same spirit as
test_panel_navigation.py: a source assertion is cheap, runs on a machine without
Chromium, and pins the exact rules that took browser measurement to discover.

Every assertion here corresponds to a defect that was observed in a real
headless render, not a hypothetical:

  * the bridge was defined twice and the older one won, so events rendered into
    the content panel instead of the Studies workspace;
  * events pushed before the panel was ever opened were silently dropped because
    their target elements did not exist yet;
  * `container-type: inline-size` on the grid itself resolved its width to 13px
    and collapsed every column;
  * the rail held `display:none` in one rule and a grid in another, so a mis-set
    breakpoint blanked the whole right-hand side.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HUD = ROOT / "web_ui" / "index.html"


class StudyPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = HUD.read_text(encoding="utf-8")

    # ── existence & registration ─────────────────────────────────────────────
    def test_panel_is_registered_with_its_quick_actions(self):
        self.assertIsNotNone(
            re.search(r"^\s+study: \['STUDYING MODE',", self.source, re.MULTILINE))
        self.assertIsNotNone(
            re.search(r"^\s+study: \['teach me',", self.source, re.MULTILINE))

    def test_every_panel_box_exists_exactly_once(self):
        for box in ("studyDoc", "studyChunk", "studyCanvas", "studySession",
                    "studyGaps", "studyCards", "studyLog", "studyLibrary"):
            with self.subTest(box=box):
                self.assertEqual(self.source.count(f'id="{box}"'), 1)

    def test_voice_names_route_to_the_panel(self):
        for alias in ("'studying':'study'", "'tutor':'study'", "'flashcards':'study'"):
            with self.subTest(alias=alias):
                self.assertIn(alias, self.source)

    # ── the bridge ───────────────────────────────────────────────────────────
    def test_bridge_is_defined_exactly_once(self):
        """Two definitions meant the last one silently won.

        A second `window.pyStudyPush =` is how study events ended up rendering
        into the content panel while the workspace stayed empty.
        """
        self.assertEqual(self.source.count("window.pyStudyPush = function"), 1)

    def test_bridge_buffers_events_until_the_panel_is_mounted(self):
        self.assertIn("mounted: false", self.source)
        self.assertIn("_study.pending.push({action, p})", self.source)
        self.assertIn("function studyMount()", self.source)
        # A mount happens on every view activation, not only the first.
        self.assertIn("studyMount();", self.source)

    def test_bridge_escapes_payloads_through_json_not_string_interpolation(self):
        # Python owns the escaping (json.dumps + <>&), the page consumes an object.
        self.assertIn("window.pyStudyPush = function(action, p)", self.source)
        self.assertIn("esc(", self.source)          # every text path is escaped
        self.assertNotIn("innerHTML = p.", self.source)

    def test_figure_images_are_rendered_from_the_asset_path(self):
        self.assertIn("study-figure", self.source)
        self.assertIn("String(fig.path)", self.source)

    def test_math_is_rendered_with_its_tex_preserved(self):
        # The page cannot typeset (no KaTeX over file://), so it must at least
        # show the exact TeX the model wrote, tagged for a future renderer.
        self.assertIn('class="katex-display"', self.source)
        self.assertIn("data-tex=", self.source)

    # ── layout rules that were measured, not guessed ─────────────────────────
    def test_grid_is_not_a_size_container(self):
        """`container-type: inline-size` on the grid collapsed it to 13px.

        Size containment makes an element's own width depend on its contents;
        when those contents are sized from the same query, the result is a
        degenerate zero-width grid. Measured: two 13.25px tracks in a 640px box.
        """
        for rule in re.findall(r"\.study-full\{[^}]*\}", self.source):
            self.assertNotIn("container-type", rule)

    def test_breakpoints_size_the_canvas_before_the_rail(self):
        """The rail must never make the canvas narrower than it was without it.

        Measured canvas widths: 1280→560, 1440→371 (two columns), 1600→338 if the
        rail appeared, 1760→473. So the rail waits for a viewport where the
        stage columns stay above their minimum.
        """
        two_col = re.search(r"@media \(min-width:(\d+)px\)\{\s*\.study-full\{grid-template-columns:repeat\(2",
                            self.source)
        rail = re.search(r"@media \(min-width:(\d+)px\)\{\s*\.study-full\{grid-template-columns:minmax\(0,1\.05fr\)",
                         self.source)
        self.assertIsNotNone(two_col, "no two-column breakpoint found")
        self.assertIsNotNone(rail, "no three-column breakpoint found")
        self.assertGreater(int(rail.group(1)), int(two_col.group(1)))

    def test_rail_visibility_has_one_unambiguous_owner(self):
        # One default (hidden) and one override (shown) — never two rules that
        # disagree at the same breakpoint. The third rule below only reflows the
        # rail once it is already visible.
        rail_rules = re.findall(r"\.study-col\.rail\{[^}]*\}", self.source)
        displays = [m.group(1) for m in
                    (re.search(r"display:(\w+)", r) for r in rail_rules) if m]
        self.assertEqual(displays.count("none"), 1, displays)
        self.assertEqual(displays.count("flex"), 1, displays)

    def test_study_children_can_shrink(self):
        # Flex children default to min-width:auto and overflowed their cards.
        self.assertRegex(self.source, r"\.study-canvas>\*\{[^}]*min-width:0")
        self.assertRegex(self.source, r"\.study-empty\{[^}]*min-width:0")

    def test_canvas_tabs_do_not_clip(self):
        self.assertRegex(self.source, r"\.study-canvas-switch button\{[^}]*white-space:nowrap")
        self.assertRegex(self.source, r"\.study-canvas-switch\{[^}]*flex-wrap:wrap")

    def test_panel_is_not_full_bleed(self):
        """Studies is a reading workspace: immersive layout hides its header.

        `is-immersive` is for single-object visualisations (globe, treemap,
        radar); the study panel needs its navigation and its scroll.
        """
        match = re.search(r"const immersive = \[([^\]]*)\]", self.source)
        self.assertIsNotNone(match)
        self.assertNotIn("'study'", match.group(1))

    # ── interaction ──────────────────────────────────────────────────────────
    def test_citations_are_clickable_and_delegated(self):
        self.assertIn("data-study-cite", self.source)
        self.assertIn("studyPageJump(", self.source)
        self.assertIn("sendPy('studyPage'", self.source)

    def test_controls_call_python_bridge_actions(self):
        for call in ("sendPy('studySync')", "sendPy('studyNext')",
                     "sendPy('studyResume')", "sendPy('studyGradeQuiz'"):
            with self.subTest(call=call):
                self.assertIn(call, self.source)

    def test_step_walkthrough_highlights_a_single_node(self):
        self.assertIn("function studyFocusStep(", self.source)
        self.assertIn("classList.add('study-stepping')", self.source)
        self.assertRegex(self.source, r"\.study-stepping \.diagram-node\.focus")


if __name__ == "__main__":
    unittest.main()
