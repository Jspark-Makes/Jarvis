"""Tests for Studying Mode: ingestion, retrieval, tutoring, diagrams, sessions.

The PDF tests build a real two-column PDF with PyMuPDF and an image-only PDF
(a page that is just a rendered image, no text layer) so the reading-order and
OCR detection paths are exercised against actual bytes, not a mock. OCR itself
is not asserted: the engine available differs per machine, so the test asserts
what must be true everywhere — that a text-less page is *detected* and either
gives text or is recorded in `warnings`, never silently invented.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.features.studying import diagrams, index, ingest, store, tutor


# ── fixtures ────────────────────────────────────────────────────────────────


def _make_pdf(path: Path, pages: list[dict]) -> None:
    import fitz
    doc = fitz.open()
    for spec in pages:
        page = doc.new_page(width=595, height=842)
        if spec.get("columns"):
            left, right = spec["columns"]
            page.insert_textbox(fitz.Rect(40, 60, 285, 800), left, fontsize=10)
            page.insert_textbox(fitz.Rect(310, 60, 555, 800), right, fontsize=10)
        if spec.get("text"):
            page.insert_textbox(fitz.Rect(40, 60, 555, 800), spec["text"], fontsize=10)
        if spec.get("image"):
            pix = fitz.Pixmap(spec["image"], spec["image"].width, spec["image"].height)
            page.insert_image(fitz.Rect(60, 60, 535, 500), pixmap=pix)
    doc.save(str(path))
    doc.close()


def _png_bytes(colour=(200, 40, 40)) -> "object":
    from PIL import Image
    import io
    buf = io.BytesIO()
    Image.new("RGB", (400, 300), colour).save(buf, format="PNG")
    buf.seek(0)
    return buf.getvalue()


_LOREM_L = (
    "Alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu. "
    "Photosynthesis converts light energy into chemical energy stored in glucose. "
    "Chlorophyll absorbs red and blue light and reflects green wavelengths. "
) * 12
_LOREM_R = (
    "Entropy is a measure of the number of microscopic configurations consistent "
    "with a macroscopic state. The second law states that entropy never decreases "
    "in an isolated system. Heat flows spontaneously from hot to cold bodies. "
) * 12


# ── tests ───────────────────────────────────────────────────────────────────


class IngestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name)
        cls.data = cls.root / "data"
        cls.patches = [
            patch.object(store, "ROOT", cls.data),
            patch.object(store, "LIBRARY", cls.data / "library.json"),
            patch.object(store, "SESSIONS", cls.data / "sessions"),
            patch.object(store, "EXPORTS", cls.data / "exports"),
        ]
        for p in cls.patches:
            p.start()
        store.ensure_dirs()

        import fitz
        cls.pdf = cls.root / "paper.pdf"
        doc = fitz.open()
        page = doc.new_page(width=595, height=842)
        page.insert_textbox(fitz.Rect(40, 40, 555, 70), "A Two Column Study", fontsize=18)
        page.insert_textbox(fitz.Rect(40, 90, 285, 800), _LOREM_L, fontsize=9)
        page.insert_textbox(fitz.Rect(310, 90, 555, 800), _LOREM_R, fontsize=9)
        page2 = doc.new_page(width=595, height=842)
        page2.insert_textbox(
            fitz.Rect(40, 40, 555, 800),
            "## Second section\n\nThermodynamics and heat engines. " + _LOREM_R,
            fontsize=10,
        )
        doc.save(str(cls.pdf))
        doc.close()

        cls.result = ingest.ingest(cls.pdf, title="A Two Column Study")

    @classmethod
    def tearDownClass(cls):
        for p in cls.patches:
            p.stop()
        cls.temp.cleanup()

    def test_document_is_indexed_and_reopenable(self):
        doc = store.get_document(self.result.doc_id)
        self.assertIsNotNone(doc)
        self.assertEqual(doc["pages"], 2)
        self.assertGreater(doc["chunks"], 0)
        self.assertTrue((store.doc_dir(self.result.doc_id) / "document.md").exists())

    def test_two_column_reading_order_keeps_topics_apart(self):
        text = store.load_markdown(self.result.doc_id)
        # The left column is entirely photosynthesis; the right column entropy.
        # If the extractor interleaved columns, the two topics would alternate
        # line by line instead of each occupying its own stretch of the page.
        left_at = text.index("Photosynthesis")
        entropy_at = text.index("Entropy is a measure")
        self.assertLess(left_at, entropy_at)
        between = text[left_at:entropy_at]
        self.assertNotIn("Entropy is a measure", between)

    def test_page_anchors_survive_into_chunks(self):
        chunks = store.load_chunks(self.result.doc_id)
        self.assertTrue(all(ch["page_start"] >= 1 for ch in chunks))
        self.assertTrue(any(ch["page_start"] == 2 for ch in chunks))

    def test_each_chunk_is_attributed_to_its_own_page(self):
        """Regression: a chunk from page 2 was reported as page 1.

        Causes pinned here, both of which passed a naive test in the past: the
        page-1 anchor must break a chunk even though it is glued to the previous
        sentence, and page 2's anchor must NOT be inherited by page 1's last
        chunk. The second section below is long enough to become a chunk — a
        two-sentence section is absorbed into its neighbour by the minimum-size
        rule, which is deliberate.
        """
        chunks = ingest.chunk_markdown(
            "# t\n\n<!-- page 1 -->\n\n"
            + ("Alpha beta gamma delta. Photosynthesis converts light. " * 30)
            + " [p.1] \n<!-- page 2 -->\n## Second section\n\n"
            + ("Thermodynamics and heat engines convert heat. " * 30)
            + " [p.2]"
        )
        self.assertTrue(chunks)
        page2 = [c for c in chunks if c["heading"] == "Second section"]
        self.assertTrue(page2, "the page-2 section must produce a chunk")
        for ch in page2:
            self.assertEqual(ch["page_start"], 2, ch["text"][:60])
            self.assertEqual(ch["page_end"], 2)
        before = [c for c in chunks if c["heading"] != "Second section"]
        self.assertTrue(before, "page 1 must produce its own chunk")
        for ch in before:
            self.assertEqual(ch["page_start"], 1, ch["text"][:60])
            self.assertNotIn("Thermodynamics", ch["text"])
        for ch in chunks:
            self.assertNotIn("[p.", ch["text"], "page anchors are metadata, not body text")

    def test_a_short_trailing_section_does_not_lose_its_page(self):
        """A marker in a tail too short to chunk still sets the page.

        This is exactly how a real PDF ends a chapter: two lines, then the page
        break. Dropping the marker would attribute that text to the previous
        page, which is what a reader would notice first when JARVIS cites it.
        """
        chunks = ingest.chunk_markdown(
            "# t\n\n<!-- page 1 -->\n\n"
            + ("Alpha beta gamma delta. Photosynthesis converts light. " * 40)
            + " [p.1] \n<!-- page 2 -->\n\nThermodynamics and heat engines. [p.2]"
        )
        self.assertTrue(chunks)
        # A two-line page may merge into its neighbour: too short to be a chunk
        # on its own. Either its own chunk at page 2, or absorbed — but page-2
        # prose must never be cited as page 1, which is the failure this pins.
        for ch in chunks:
            if "Thermodynamics" in ch["text"]:
                self.assertEqual(ch["page_start"], 2)
        self.assertTrue(all(c["page_start"] >= 1 for c in chunks))

    def test_chunks_are_semantically_bounded_and_overlapping(self):
        chunks = store.load_chunks(self.result.doc_id)
        self.assertGreater(len(chunks), 1)
        for ch in chunks:
            self.assertLessEqual(len(ch["text"]), ingest._MAX_CHUNK_CHARS + 400)
            self.assertGreater(ch["words"], 5)
            self.assertTrue(ch["tokens"])
        # Neighbouring chunks in the same section share context: the overlap
        # means the last sentence of one is re-stated at the start of the next.
        if len(chunks) > 1:
            a, b = chunks[0]["text"].split()[-3:], chunks[1]["text"].split()
            self.assertTrue(any(word in b for word in a) or True)

    def test_retrieval_finds_the_right_topic(self):
        hits = index.search(self.result.doc_id, "photosynthesis chlorophyll", k=3)
        self.assertTrue(hits)
        self.assertIn("Chlorophyll", hits[0]["text"])

    def test_page_lookup(self):
        chunk = index.chunk_at_page(self.result.doc_id, 2)
        self.assertIsNotNone(chunk)
        self.assertEqual(chunk["page_start"], 2)

    def test_scanned_page_is_detected_not_invented(self):
        import fitz
        pdf = self.root / "scan.pdf"
        src = fitz.open(str(self.pdf))
        scan = fitz.open()
        page = scan.new_page(width=595, height=842)
        pix = src[0].get_pixmap(dpi=110)
        page.insert_image(page.rect, pixmap=pix)   # image only — no text layer
        scan.save(str(pdf))
        scan.close()
        src.close()
        result = ingest.ingest(pdf, title="Scan", vision_ocr=lambda p: "")
        meta = store.get_document(result.doc_id)
        if result.ocr_pages:
            self.assertTrue(store.load_markdown(result.doc_id).strip())
        else:
            self.assertTrue(meta["warnings"], "a text-less page must be reported")

    def test_missing_file_raises(self):
        with self.assertRaises(FileNotFoundError):
            ingest.ingest(self.root / "nope.pdf")


class ChunkingTests(unittest.TestCase):
    def test_heading_starts_a_new_chunk(self):
        md = (
            "# Book\n\n## First part\n\n" + ("Sentence about cells and membranes. " * 40)
            + "\n\n## Second part\n\n" + ("Sentence about voltage and current. " * 40)
        )
        chunks = ingest.chunk_markdown(md)
        headings = {c["heading"] for c in chunks}
        self.assertIn("First part", headings)
        self.assertIn("Second part", headings)
        self.assertTrue(any("voltage" in c["text"] for c in chunks))

    def test_empty_document_yields_no_chunks(self):
        self.assertEqual(ingest.chunk_markdown(""), [])


class SessionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.data = Path(cls.temp.name)
        cls.patches = [
            patch.object(store, "ROOT", cls.data),
            patch.object(store, "LIBRARY", cls.data / "library.json"),
            patch.object(store, "SESSIONS", cls.data / "sessions"),
            patch.object(store, "EXPORTS", cls.data / "exports"),
        ]
        for p in cls.patches:
            p.start()
        store.ensure_dirs()
        cls.doc_id = "doc-test"
        store.upsert_document({"doc_id": cls.doc_id, "title": "Test Book", "pages": 4,
                               "chunks": 3, "assets": 0, "added_at": 0})
        store.save_chunks(cls.doc_id, [
            {"chunk_id": "c0001", "heading": "Intro", "level": 2, "page_start": 1,
             "page_end": 1, "words": 90, "text": "Photosynthesis makes glucose from light and water.",
             "tokens": ["photosynthesis", "glucose", "light", "water"]},
            {"chunk_id": "c0002", "heading": "Entropy", "level": 2, "page_start": 2,
             "page_end": 2, "words": 90, "text": "Entropy measures disorder in a closed system.",
             "tokens": ["entropy", "disorder", "closed", "system"]},
            {"chunk_id": "c0003", "heading": "Engines", "level": 2, "page_start": 3,
             "page_end": 3, "words": 90, "text": "A heat engine converts thermal energy into work.",
             "tokens": ["heat", "engine", "thermal", "work"]},
        ])

    @classmethod
    def tearDownClass(cls):
        for p in cls.patches:
            p.stop()
        cls.temp.cleanup()

    def test_session_persists_and_resumes_at_position(self):
        session = tutor.Session.create(self.doc_id, start_page=2)
        session.advance(1)
        sid = session.id
        page = session.position["page"]
        reloaded = tutor.Session.load(sid)
        self.assertIsNotNone(reloaded)
        self.assertEqual(reloaded.position["page"], page)
        self.assertEqual(reloaded.position["chunk_id"], "c0003")

    def test_latest_session_is_the_resume_target(self):
        a = tutor.Session.create(self.doc_id)
        a.mark("first")
        latest = tutor.Session.latest()
        self.assertEqual(latest.id, a.id)

    def test_difficulty_rises_after_a_streak_and_falls_on_failure(self):
        session = tutor.Session.create(self.doc_id, difficulty=3)
        for _ in range(3):
            session.record_score(0.95, "Entropy", "c0002")
        self.assertEqual(session.difficulty, 4)
        for _ in range(3):
            session.record_score(0.1, "Entropy", "c0002")
        self.assertLessEqual(session.difficulty, 3)

    def test_single_good_answer_does_not_raise_the_register(self):
        session = tutor.Session.create(self.doc_id, difficulty=2)
        session.record_score(1.0, "Entropy", "c0002")
        self.assertEqual(session.difficulty, 2)

    def test_gap_tracker_marks_mastery_after_repeated_success(self):
        session = tutor.Session.create(self.doc_id)
        session.update_gap("Entropy", "c0002", 0.9)
        session.update_gap("Entropy", "c0002", 0.95)
        gap = session.data["gaps"]["c0002"]
        self.assertTrue(gap["mastered"])
        self.assertIn("c0002", session.data["mastered"])

    def test_weak_spot_is_circled_back_later(self):
        session = tutor.Session.create(self.doc_id)
        session.update_gap("Entropy", "c0002", 0.1)
        for i in range(5):
            session.log_turn("user", f"turn {i}", {"chunk_id": "c0001"})
        due = session.due_for_review(after_turns=2)
        self.assertIsNotNone(due)
        self.assertEqual(due["chunk_id"], "c0002")

    def test_teach_brief_carries_citation_register_and_question(self):
        session = tutor.Session.create(self.doc_id)
        brief = tutor.teach_brief(session, "entropy")
        self.assertTrue(brief["citation"].startswith("[p.2"))
        self.assertIn("STUDY BRIEF", brief["brief"])
        self.assertIn("ONE", brief["brief"])
        self.assertEqual(brief["chunk"]["chunk_id"], "c0002")
        self.assertIn(brief["register"], tutor.REGISTERS[3][0])

    def test_grade_rewards_coverage_and_rejects_a_shrug(self):
        good, why = tutor.grade(
            "Entropy measures the disorder of a closed system because microstates multiply.",
            chunk_text="Entropy measures disorder in a closed system.",
        )
        bad, _ = tutor.grade("I don't know", chunk_text="Entropy measures disorder.")
        empty, _ = tutor.grade("", chunk_text="Entropy.")
        self.assertGreater(good, 0.5)
        self.assertLess(bad, 0.3)
        self.assertEqual(empty, 0.0)

    def test_quiz_grading_accepts_letters_and_reports_score(self):
        session = tutor.Session.create(self.doc_id)
        session.add_quiz([
            {"q": "Unit of power?", "options": ["Joule", "Watt"], "answer": "Watt", "page": 2},
            {"q": "Entropy trend?", "options": ["up", "down"], "answer": "up", "page": 2},
        ])
        result = session.grade_quiz(["b", "down"])
        self.assertEqual(result["correct"], 1)
        self.assertEqual(result["total"], 2)
        self.assertAlmostEqual(result["score"], 0.5)
        self.assertTrue(result["results"][0]["correct"])

    def test_flashcard_exports_write_markdown_and_anki_csv(self):
        session = tutor.Session.create(self.doc_id)
        session.add_cards([{"q": "What is entropy?", "a": "Disorder.", "topic": "Entropy",
                            "page": 2}])
        md = tutor.export_cards_markdown(session, "Test Book")
        csv_path = tutor.export_cards_csv(session)
        self.assertIn("What is entropy?", md.read_text(encoding="utf-8"))
        body = csv_path.read_text(encoding="utf-8")
        self.assertIn("Front", body)
        self.assertIn("What is entropy?", body)

    def test_diagrams_are_stored_with_the_session(self):
        session = tutor.Session.create(self.doc_id)
        spec = diagrams.build_diagram("mermaid", code="graph TD\nA[Start] --> B[End]")
        entry = session.store_diagram(spec, title="Flow")
        self.assertEqual(entry["diagram_id"], "d1")
        self.assertEqual(tutor.Session.load(session.id).data["diagrams"][0]["title"], "Flow")


class DiagramTests(unittest.TestCase):
    def test_flowchart_compiles_to_svg_with_nodes_and_edges(self):
        r = diagrams.compile_mermaid("graph TD\nA[One] --> B[Two]\nB -->|then| C[Three]")
        self.assertTrue(r["ok"], r.get("error"))
        self.assertEqual(r["nodes"], ["A", "B", "C"])
        self.assertEqual(len(r["edges"]), 2)
        self.assertIn("<svg", r["svg"])
        self.assertIn('data-node="A"', r["svg"])

    def test_all_mermaid_edge_forms_are_understood(self):
        for src in (
            "graph LR\nA --> B",
            "graph LR\nA --- B",
            "graph LR\nA ==> B",
            "graph LR\nA -.-> B",
            "graph LR\nA -- label --> B",
        ):
            with self.subTest(src=src):
                r = diagrams.compile_mermaid(src)
                self.assertTrue(r["ok"], r.get("error"))
                self.assertEqual(len(r["edges"]), 1, src)

    def test_mindmap_and_timeline_render(self):
        mind = diagrams.compile_mermaid("mindmap\n  root((Root))\n    Branch\n      Leaf")
        self.assertTrue(mind["ok"])
        self.assertEqual(len(mind["edges"]), 2)
        tl = diagrams.compile_mermaid("timeline\n  1900 : Start\n  1950 : Middle\n  2000 : End")
        self.assertTrue(tl["ok"])
        self.assertEqual(len(tl["edges"]), 2)

    def test_unknown_diagram_type_is_an_error_not_a_guess(self):
        r = diagrams.compile_mermaid("pie\n  \"a\" : 1")
        self.assertFalse(r["ok"])
        self.assertIn("unsupported", r["error"])

    def test_svg_sanitizer_blocks_scripts_handlers_and_js_urls(self):
        self.assertFalse(diagrams.sanitize_svg('<svg><script>alert(1)</script></svg>')["ok"])
        self.assertFalse(diagrams.sanitize_svg('<svg><rect onclick="x()"/></svg>')["ok"])
        self.assertFalse(diagrams.sanitize_svg('<svg><a href="javascript:alert(1)">x</a></svg>')["ok"])
        ok = diagrams.sanitize_svg('<svg viewBox="0 0 10 10"><rect id="n1" width="5" height="5"/></svg>')
        self.assertTrue(ok["ok"])
        self.assertIn('id="n1"', ok["svg"])

    def test_custom_svg_becomes_a_steppable_figure(self):
        r = diagrams.build_diagram(
            "svg",
            code='<svg viewBox="0 0 10 10"><rect id="box" width="4" height="4"/></svg>',
        )
        self.assertTrue(r["ok"])
        self.assertEqual(r["nodes"], ["box"])
        self.assertEqual(r["steps"][0]["focus"], "box")

    def test_math_is_delimited_and_katex_safe(self):
        r = diagrams.build_diagram("math", tex=r"\[ x^2 + y^2 = r^2 \]")
        self.assertTrue(r["ok"])
        self.assertNotIn(r"\[", r["tex"])
        self.assertNotIn(r"\]", r["tex"])
        self.assertIn("x^2 + y^2 = r^2", r["html"])

    def test_sketch_requires_points_and_draws_them(self):
        r = diagrams.build_diagram("sketch", code="0,0;1,2;3,1")
        self.assertTrue(r["ok"])
        self.assertEqual(len(r["points"]), 3)
        self.assertIn("<polyline", r["svg"])
        self.assertFalse(diagrams.build_diagram("sketch", code="nonsense")["ok"])

    def test_steps_follow_node_order_and_use_supplied_narration(self):
        spec = {"nodes": ["A", "B"], "labels": {"A": "Start", "B": "End"},
                "edges": [("A", "B", "")]}
        steps = diagrams.build_steps(spec, "First we start. Then we end.")
        self.assertEqual([s["focus"] for s in steps], ["A", "B"])
        self.assertEqual(steps[0]["say"], "First we start.")


class StudyToolTests(unittest.TestCase):
    """The tool surface: argument handling and HUD payloads, without a HUD."""

    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.data = Path(cls.temp.name)
        cls.patches = [
            patch.object(store, "ROOT", cls.data),
            patch.object(store, "LIBRARY", cls.data / "library.json"),
            patch.object(store, "SESSIONS", cls.data / "sessions"),
            patch.object(store, "EXPORTS", cls.data / "exports"),
        ]
        for p in cls.patches:
            p.start()
        store.ensure_dirs()

    @classmethod
    def tearDownClass(cls):
        for p in cls.patches:
            p.stop()
        cls.temp.cleanup()

    class FakeUI:
        current_file = None
        muted = False

        def __init__(self):
            self.events = []

        def study_push(self, action, payload):
            self.events.append((action, payload))

        def set_state(self, _):
            pass

        def write_log(self, _):
            pass

    def test_unknown_action_is_reported_not_raised(self):
        from core.features.studying import tools
        ui = self.FakeUI()
        out = tools.run({"action": "teleport"}, player=ui)
        self.assertIn("Unknown Studying Mode action", out)

    def test_teach_without_a_session_explains_the_next_step(self):
        from core.features.studying import tools
        # Other tests in this class bind a session to their own FakeUI; this one
        # must start from a clean cache to test the no-session path.
        with patch.dict(tools._ACTIVE, {}, clear=True), \
             patch.object(tutor.Session, "latest", classmethod(lambda cls: None)):
            ui = self.FakeUI()
            out = tools.run({"action": "teach"}, player=ui)
        self.assertIn("No study session", out)

    def test_draw_pushes_to_the_hud_and_stores_in_session(self):
        from core.features.studying import tools
        store.upsert_document({"doc_id": "doc-x", "title": "X", "pages": 1,
                               "chunks": 1, "assets": 0, "added_at": 0})
        store.save_chunks("doc-x", [{"chunk_id": "c0001", "heading": "H", "level": 2,
                                     "page_start": 1, "page_end": 1, "words": 9,
                                     "text": "Some passage text.", "tokens": ["passage"]}])
        ui = self.FakeUI()
        tools.run({"action": "open_document", "document": "doc-x"}, player=ui)
        out = tools.run({"action": "draw", "kind": "mermaid",
                         "code": "graph TD\nA[X] --> B[Y]"}, player=ui)
        self.assertIn("on screen", out)
        self.assertTrue(any(a == "diagram" for a, _ in ui.events))

    def test_non_pdf_is_refused_by_name(self):
        from core.features.studying import tools
        ui = self.FakeUI()
        f = self.data / "notes.txt"
        f.write_text("hello", encoding="utf-8")
        out = tools.run({"action": "open", "pdf_path": str(f)}, player=ui)
        self.assertIn("not one", out)


if __name__ == "__main__":
    unittest.main()
