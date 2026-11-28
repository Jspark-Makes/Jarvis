"""End-to-end smoke of the `studying` tool surface, with a fake HUD.

Builds a real two-page PDF, then drives the exact action sequence a Live session
would: open -> teach -> grade -> draw -> steps -> cards -> quiz -> quiz_answer ->
export -> dashboard -> position -> figures -> search -> save -> resume.

This is the flow nothing else covers: tools.py wires ingest, tutor, diagrams and
session persistence together, and a mistake in that wiring (a wrong keyword, a
missing payload key) would not show up in the unit tests for any one module.
"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.features.studying import store, tools


class FakeHud:
    current_file = None
    muted = False

    def __init__(self, current_file=None):
        self.events = []
        self.current_file = current_file

    def study_push(self, action, payload):
        self.events.append((action, payload))

    def set_state(self, _):
        pass

    def write_log(self, _):
        pass

    def actions(self):
        return [a for a, _ in self.events]


def _build_pdf(path: Path) -> None:
    import fitz
    from PIL import Image
    import io

    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    body = (
        "Entropy is a measure of the number of microscopic configurations consistent "
        "with a macroscopic state. In an isolated system entropy never decreases. "
        "Heat flows spontaneously from a hot body to a cold body because that "
        "direction has overwhelmingly more microstates. A reversible process keeps "
        "entropy constant, while every real process raises it. "
    ) * 10
    page.insert_textbox(fitz.Rect(40, 40, 555, 800),
                        "## 3.2 Entropy and the Second Law\n\n" + body, fontsize=10)

    buf = io.BytesIO()
    Image.new("RGB", (300, 200), (30, 90, 120)).save(buf, format="PNG")
    buf.seek(0)
    page2 = doc.new_page(width=595, height=842)
    page2.insert_image(fitz.Rect(60, 60, 535, 380), stream=buf.read())
    page2.insert_text(
        fitz.Point(60, 400),
        "Figure 3.1 — Heat engine between two reservoirs.", fontsize=9)
    page2.insert_textbox(
        fitz.Rect(40, 430, 555, 800),
        "A heat engine converts thermal energy into work. Its efficiency is "
        "bounded by the Carnot limit, which depends only on the two reservoir "
        "temperatures. No engine can exceed it.", fontsize=10)
    doc.save(str(path))
    doc.close()


class StudyToolEndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.data = Path(cls.temp.name)
        cls.patches = [
            patch.object(store, "ROOT", cls.data / "studying"),
            patch.object(store, "LIBRARY", cls.data / "studying" / "library.json"),
            patch.object(store, "SESSIONS", cls.data / "studying" / "sessions"),
            patch.object(store, "EXPORTS", cls.data / "studying" / "exports"),
        ]
        for p in cls.patches:
            p.start()
        store.ensure_dirs()
        with patch.dict(tools._ACTIVE, {}, clear=True):
            cls.pdf = cls.data / "thermo.pdf"
            _build_pdf(cls.pdf)
            cls.hud = FakeHud()
            cls.open_result = tools.run({"action": "open", "pdf_path": str(cls.pdf)}, player=cls.hud)

    @classmethod
    def tearDownClass(cls):
        for p in cls.patches:
            p.stop()
        cls.temp.cleanup()

    def run_action(self, args):
        return tools.run(args, player=self.hud)

    def test_open_indexes_the_document_and_fills_the_panel(self):
        self.assertIn("Opened", self.open_result)
        self.assertIn("2 pages", self.open_result)
        doc = store.list_documents()[0]
        self.assertEqual(doc["pages"], 2)
        self.assertGreater(doc["chunks"], 0)
        self.assertGreaterEqual(doc["assets"], 1, "the embedded figure must be catalogued")
        self.assertIn("session", self.hud.actions())

    def test_teach_returns_a_brief_with_register_citation_and_one_question(self):
        out = self.run_action({"action": "teach", "topic": "entropy"})
        self.assertIn("STUDY BRIEF", out)
        self.assertIn("[p.", out)
        self.assertIn("ONE", out)
        teach = [p for a, p in self.hud.events if a == "teach"][-1]
        self.assertIn("register", teach)
        self.assertTrue(teach["citation"].startswith("[p."))
        self.assertIn("chunk", teach)
        self.assertTrue(teach["chunk"]["chunk_id"])

    def test_grade_updates_the_gap_profile_and_asks_for_a_repair(self):
        self.run_action({"action": "teach", "topic": "entropy"})
        out = self.run_action({"action": "grade", "answer": "no idea"})
        self.assertIn("STUDY BRIEF", out)
        grade = [p for a, p in self.hud.events if a == "grade"][-1]
        self.assertLess(grade["score"], 0.5)
        self.assertTrue(grade["weak_spots"], "a failed check-in must be recorded as a gap")

        good = self.run_action({
            "action": "grade",
            "answer": "Entropy counts the microscopic configurations of a macrostate, "
                      "and in an isolated system it never decreases.",
        })
        self.assertIn("STUDY BRIEF", good)

    def test_draw_then_steps_focus_nodes_in_order(self):
        out = self.run_action({
            "action": "draw", "kind": "mermaid",
            "code": "graph TD\nA[Heat in] --> B{Reversible?}\nB -->|yes| C[Isentropic]\nB -->|no| D[Entropy rises]",
            "title": "Heat engine",
        })
        self.assertIn("on screen", out)
        diagram = [p for a, p in self.hud.events if a == "diagram"][-1]["diagram"]
        self.assertTrue(diagram["ok"])
        self.assertEqual(diagram["nodes"], ["A", "B", "C", "D"])
        self.assertIn("<svg", diagram["svg"])

        out = self.run_action({"action": "steps"})
        self.assertIn("steps queued", out)
        steps = [p for a, p in self.hud.events if a == "steps"][-1]["diagram"]["steps"]
        self.assertEqual([s["focus"] for s in steps], ["A", "B", "C", "D"])

    def test_sketch_change_redraws_with_the_new_code(self):
        self.run_action({"action": "draw", "kind": "sketch", "code": "0,0;1,2;2,1"})
        out = self.run_action({"action": "sketch_change", "kind": "sketch",
                               "code": "0,0;1,2;2,1;3,3"})
        self.assertIn("on screen", out)
        sketch = [p for a, p in self.hud.events if a == "diagram"][-1]["diagram"]
        self.assertEqual(len(sketch["points"]), 4)

    def test_math_lands_on_the_math_tab(self):
        out = self.run_action({"action": "draw", "kind": "math",
                               "tex": r"\Delta S \geq \oint \frac{\delta Q}{T}"})
        self.assertIn("formula", out)
        spec = [p for a, p in self.hud.events if a == "diagram"][-1]["diagram"]
        self.assertEqual(spec["kind"], "math")
        self.assertIn("Delta S", spec["html"])

    def test_figures_are_listed_and_openable(self):
        out = self.run_action({"action": "figures"})
        self.assertIn("figure", out.lower())
        figure = [p for a, p in self.hud.events if a == "figures"][-1]["figures"][0]
        self.assertGreaterEqual(figure["page"], 1)
        self.assertEqual(figure["kind"], "image")
        out = self.run_action({"action": "show_figure", "figure_id": figure["asset_id"]})
        self.assertIn("on screen", out)

    def test_search_and_position_and_outline(self):
        self.assertIn("passage", self.run_action({"action": "search", "query": "carnot limit"}).lower())
        out = self.run_action({"action": "position", "direction": "next"})
        self.assertIn("Moved to page", out)
        out = self.run_action({"action": "position", "page": 2})
        self.assertIn("page 2", out)
        self.run_action({"action": "outline"})

    def test_cards_export_to_markdown_and_anki(self):
        out = self.run_action({
            "action": "cards",
            "cards": [
                {"q": "State the second law.", "a": "Entropy never decreases in an isolated system.", "page": 1},
                {"q": "What bounds engine efficiency?", "a": "The Carnot limit.", "page": 2},
            ],
        })
        self.assertIn("2 flashcard", out)
        exports = [p for a, p in self.hud.events if a == "cards"][-1]["exports"]
        self.assertEqual(len(exports), 2)
        md = Path(exports[0]).read_text(encoding="utf-8")
        self.assertIn("State the second law.", md)
        csv_text = Path(exports[1]).read_text(encoding="utf-8")
        self.assertIn("Front", csv_text)
        self.assertIn("Carnot", csv_text)

    def test_quiz_is_graded_and_recorded(self):
        out = self.run_action({
            "action": "quiz",
            "questions": [
                {"q": "Entropy of an isolated system...", "options": ["never decreases", "never increases"],
                 "answer": "never decreases", "page": 1},
                {"q": "Efficiency is bounded by...", "options": ["Carnot limit", "infinity"],
                 "answer": "Carnot limit", "page": 2},
            ],
        })
        self.assertIn("question", out)
        out = self.run_action({"action": "quiz_answer", "answers": ["a", "Carnot limit"]})
        self.assertIn("2 of 2 right", out)
        result = [p for a, p in self.hud.events if a == "quiz_result"][-1]["result"]
        self.assertEqual(result["correct"], 2)

    def test_save_then_resume_reopens_the_same_position(self):
        self.run_action({"action": "position", "page": 2})
        out = self.run_action({"action": "save", "note": "stopped at the engine"})
        self.assertIn("Saved", out)
        with patch.dict(tools._ACTIVE, {}, clear=True):
            fresh = FakeHud()
            out = tools.run({"action": "resume"}, player=fresh)
        self.assertIn("Resumed", out)
        self.assertIn("page 2", out)
        self.assertIn("session", fresh.actions())

    def test_dashboard_reports_register_position_and_gaps(self):
        out = self.run_action({"action": "dashboard"})
        self.assertIn("Register", out)
        self.assertIn("page", out)

    def test_export_session_writes_a_readable_note(self):
        out = self.run_action({"action": "export", "what": "session"})
        self.assertIn("Exported to", out)
        path = Path(out.split("Exported to ", 1)[1])
        text = path.read_text(encoding="utf-8")
        self.assertIn("Study session", text)
        self.assertIn("## Transcript", text)

    def test_unknown_action_and_non_pdf_path_are_reported_not_raised(self):
        self.assertIn("Unknown Studying Mode action", self.run_action({"action": "nope"}))
        txt = self.data / "notes.md"
        txt.write_text("x", encoding="utf-8")
        out = self.run_action({"action": "open", "pdf_path": str(txt)})
        self.assertIn("not one", out)
        out = self.run_action({"action": "open", "pdf_path": str(self.data / "missing.pdf")})
        self.assertIn("could not find", out.lower())


if __name__ == "__main__":
    unittest.main()
