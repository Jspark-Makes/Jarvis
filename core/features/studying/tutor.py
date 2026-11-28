"""Pedagogical layer: Socratic pacing, adaptive difficulty, citations, gaps.

DESIGN CONSTRAINT — WHY THIS IS MOSTLY DETERMINISTIC

    The tutor rules below could be one paragraph of prose in the system prompt:
    "ask one question at a time, adapt to the student, cite your sources". In
    practice a voice model under time pressure drifts back to lecturing, and the
    drift is invisible until the student is three paragraphs deep with no
    foothold. So the rules that must ALWAYS hold are enforced in code:

      * teach_next() picks the passage, the register, the citation form and the
        check-in question format, and returns a brief the model expands. The
        model writes the words; this module decides the shape. That is what keeps
        "one digestible snippet, then a conceptual check" true turn after turn.
      * grade() turns the student's answer into a score and updates the gap
        profile BEFORE the model sees it, so a weak answer cannot be praised.
      * citations are stable, machine-readable tokens (`[p.41]`, `[p.41 › 3.2]`)
        that the HUD turns into clickable links. A sentence without one is
        visibly uncited, which is the point.

    Difficulty is a 1–5 register, not a vibe: 1 ELI5 (analogy, no notation),
    2 foundation (plain language, one example), 3 undergraduate (formal terms,
    worked example), 4 graduate (assumptions, edge cases, main equations),
    5 postgraduate (first principles, derivations, open problems). Movement is
    a rolling window of recent scores, so one lucky answer does not jump a
    student to postgraduate rigour and one bad day does not demote them into
    baby talk.
"""

from __future__ import annotations

import html
import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from core.features.studying import index, store

REGISTERS = {
    1: ("ELI5", "Explain like I am five using one concrete everyday analogy. No formulas, "
               "no jargon, no numbered lists. Maximum 3 short sentences."),
    2: ("FOUNDATION", "Plain language with one worked example. Introduce each term the "
                      "first time it appears. Maximum 4 short sentences."),
    3: ("UNDERGRADUATE", "Use the formal terms, state the key relationship, and give one "
                         "worked step-through. Maximum 5 sentences."),
    4: ("GRADUATE", "Be precise: name the assumptions and the edge cases, give the governing "
                    "equations, and point at where the simple picture breaks."),
    5: ("POSTGRADUATE", "First-principles treatment: derive, do not assert. State the "
                        "theorem/equation, the assumptions it needs, and one open problem."),
}

_CHECK_IN = {
    1: 'Ask ONE concrete question with two possible answers ("Is the sun a planet or a star?").',
    2: 'Ask ONE question that makes the student restate the idea in their own words.',
    3: 'Ask ONE "why" or "what happens if" question that tests the mechanism, not the wording.',
    4: 'Ask ONE question about a limiting case, an assumption, or a counterexample.',
    5: 'Ask ONE question that requires deriving or bounding the result themselves.',
}

_WEAK_HINTS = (
    "no idea", "don't know", "do not know", "dunno", "not sure", "no clue",
    "i don't get", "i dont get", "confused", "lost", "makes no sense",
    "i don't understand", "i dont understand",
)
_STRONG_HINTS = (
    "because", "therefore", "which means", "so that", "in other words",
    "specifically", "for example", "the reason",
)


# ── session ──────────────────────────────────────────────────────────────────


@dataclass
class GapEntry:
    topic: str
    chunk_id: str
    score: float = 0.0
    attempts: int = 0
    last_seen: float = field(default_factory=time.time)
    mastered: bool = False

    def to_dict(self) -> dict:
        return {
            "topic": self.topic, "chunk_id": self.chunk_id, "score": round(self.score, 2),
            "attempts": self.attempts, "last_seen": self.last_seen,
            "mastered": self.mastered,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "GapEntry":
        return cls(
            topic=d.get("topic", ""), chunk_id=d.get("chunk_id", ""),
            score=float(d.get("score", 0)), attempts=int(d.get("attempts", 0)),
            last_seen=float(d.get("last_seen", time.time())),
            mastered=bool(d.get("mastered", False)),
        )


class Session:
    """Persistent state of one study session.

    Everything the checklist calls "session state" lives here and is written to
    disk on every mutation: exact position (doc, chunk, page), the conversation,
    the diagrams drawn, the flashcard/quiz sets, the gap profile and difficulty.
    It is reloaded on `study_resume` after a reboot.
    """

    def __init__(self, data: dict):
        self.data = data
        self._path = store.session_dir(self.id) / "session.json"

    # construction ────────────────────────────────────────────────────────────
    @classmethod
    def create(cls, doc_id: str, difficulty: int = 3, start_page: int = 1) -> "Session":
        store.ensure_dirs()
        sid = store.new_id("st-")
        chunk = index.chunk_at_page(doc_id, start_page) if start_page else None
        data = {
            "session_id": sid,
            "doc_id": doc_id,
            "created_at": time.time(),
            "updated_at": time.time(),
            "position": {
                "chunk_id": chunk["chunk_id"] if chunk else "",
                "page": chunk.get("page_start", start_page) if chunk else start_page,
                "heading": chunk.get("heading", "") if chunk else "",
                "index": 0,
            },
            "difficulty": max(1, min(5, int(difficulty or 3))),
            "scores": [],
            "history": [],
            "gaps": {},
            "mastered": [],
            "diagrams": [],
            "cards": [],
            "quiz": [],
            "quiz_answers": [],
            "turns": 0,
            "started_at": time.time(),
        }
        session = cls(data)
        session.save()
        return session

    @classmethod
    def load(cls, session_id: str) -> Optional["Session"]:
        path = store.session_dir(session_id) / "session.json"
        data = store.read_json(path, None)
        if not isinstance(data, dict) or not data.get("session_id"):
            return None
        return cls(data)

    @classmethod
    def latest(cls) -> Optional["Session"]:
        """Most recently touched session — what "resume studying" means."""
        if not store.SESSIONS.exists():
            return None
        best_path, best_mtime = None, -1.0
        for child in store.SESSIONS.iterdir():
            path = child / "session.json"
            if not path.exists():
                continue
            mtime = path.stat().st_mtime
            if mtime > best_mtime:
                best_path, best_mtime = path, mtime
        if best_path is None:
            return None
        return cls.load(best_path.parent.name)

    # basics ──────────────────────────────────────────────────────────────────
    @property
    def id(self) -> str:
        return self.data["session_id"]

    @property
    def doc_id(self) -> str:
        return self.data["doc_id"]

    @property
    def position(self) -> dict:
        return self.data.setdefault("position", {"chunk_id": "", "page": 1, "heading": "", "index": 0})

    @property
    def difficulty(self) -> int:
        return int(self.data.get("difficulty", 3))

    def save(self) -> None:
        self.data["updated_at"] = time.time()
        store.atomic_write_json(self._path, self.data)

    def turns(self) -> int:
        return len(self.data.get("history", []))

    def log_turn(self, role: str, text: str, extra: Optional[dict] = None) -> None:
        entry = {"role": role, "text": text, "t": time.time()}
        if extra:
            entry.update(extra)
        self.data.setdefault("history", []).append(entry)
        # Bounded: a three-hour session must not grow the file without limit,
        # but the tail is what "what did we just cover" needs.
        if len(self.data["history"]) > 400:
            self.data["history"] = self.data["history"][-300:]
        self.data["turns"] = len(self.data["history"])
        self.save()

    # position ────────────────────────────────────────────────────────────────
    def set_position(self, chunk: Optional[dict] = None, page: int = 0,
                     chunk_index: Optional[int] = None) -> dict:
        """Move the reader. `chunk_index` — not `index`: that name is the
        module this method calls (`index.chunk_at_page`), and a parameter of the
        same name shadows it into None for the whole body."""
        pos = self.position
        if chunk is not None:
            pos["chunk_id"] = chunk.get("chunk_id", "")
            pos["page"] = chunk.get("page_start", pos.get("page", 1))
            pos["heading"] = chunk.get("heading", "")
            pos["index"] = self._chunk_index(chunk.get("chunk_id", ""))
        if page:
            hit = index.chunk_at_page(self.doc_id, page)
            if hit:
                pos["chunk_id"] = hit["chunk_id"]
                pos["page"] = hit.get("page_start", page)
                pos["heading"] = hit.get("heading", "")
                pos["index"] = self._chunk_index(hit["chunk_id"])
            else:
                pos["page"] = page
        if chunk_index is not None:
            chunks = store.load_chunks(self.doc_id)
            if chunks:
                i = max(0, min(len(chunks) - 1, chunk_index))
                pos["index"] = i
                pos["chunk_id"] = chunks[i]["chunk_id"]
                pos["page"] = chunks[i].get("page_start", pos.get("page", 1))
                pos["heading"] = chunks[i].get("heading", "")
        self.save()
        return pos

    def _chunk_index(self, chunk_id: str) -> int:
        for i, ch in enumerate(store.load_chunks(self.doc_id)):
            if ch["chunk_id"] == chunk_id:
                return i
        return 0

    def current_chunk(self) -> Optional[dict]:
        chunks = store.load_chunks(self.doc_id)
        if not chunks:
            return None
        cid = self.position.get("chunk_id")
        for ch in chunks:
            if ch["chunk_id"] == cid:
                return ch
        i = int(self.position.get("index", 0) or 0)
        if 0 <= i < len(chunks):
            return chunks[i]
        return chunks[0]

    def advance(self, steps: int = 1) -> Optional[dict]:
        chunks = store.load_chunks(self.doc_id)
        if not chunks:
            return None
        cur = self.current_chunk()
        base = int(self.position.get("index", 0) or 0)
        if cur is not None:
            for i, ch in enumerate(chunks):
                if ch["chunk_id"] == cur["chunk_id"]:
                    base = i
                    break
        target = max(0, min(len(chunks) - 1, base + steps))
        self.set_position(chunk_index=target)
        return chunks[target]

    def bookmarks(self) -> list[dict]:
        return [h for h in self.data.get("history", []) if h.get("kind") == "mark"]

    def mark(self, note: str = "") -> dict:
        pos = self.position
        entry = {
            "role": "system", "kind": "mark", "text": note or "",
            "chunk_id": pos.get("chunk_id", ""), "page": pos.get("page", 1),
            "heading": pos.get("heading", ""), "t": time.time(),
        }
        self.data.setdefault("history", []).append(entry)
        self.save()
        return entry

    # difficulty ──────────────────────────────────────────────────────────────
    def record_score(self, score: float, topic: str = "", chunk_id: str = "",
                     note: str = "") -> int:
        """Store a score and move the register if the trend warrants it."""
        clip = max(0.0, min(1.0, float(score)))
        self.data.setdefault("scores", []).append(clip)
        self.data["scores"] = self.data["scores"][-12:]
        if topic and chunk_id:
            self.update_gap(topic, chunk_id, clip, note)
        self.data["difficulty"] = self._regulate()
        self.save()
        return self.difficulty

    def _regulate(self) -> int:
        """Move one register at most, based on the last three scores.

        Asymmetric on purpose: an average of 0.8+ earns ONE level up (a good
        streak should not leap a student from analogy to derivation in a single
        turn), while 0.4 or below drops a level immediately, because continuing
        above a student's level is what loses them.
        """
        regs = self.data.setdefault("registers", [])
        level = self.difficulty
        scores = self.data.get("scores", [])
        if len(scores) < 3:
            return level
        window = scores[-3:]
        avg = sum(window) / len(window)
        if avg >= 0.8:
            level += 1
        elif avg <= 0.4:
            level -= 1
        level = max(1, min(5, level))
        if level != self.difficulty:
            regs.append({"from": self.difficulty, "to": level, "avg": round(avg, 2),
                         "t": time.time()})
            self.data["registers"] = regs[-20:]
        return level

    def register(self) -> tuple[str, str]:
        return REGISTERS.get(self.difficulty, REGISTERS[3])

    # gaps ────────────────────────────────────────────────────────────────────
    def update_gap(self, topic: str, chunk_id: str, score: float, note: str = "") -> GapEntry:
        gaps = self.data.setdefault("gaps", {})
        key = chunk_id or topic
        entry = (GapEntry.from_dict(gaps[key]) if key in gaps
                 else GapEntry(topic=topic or chunk_id, chunk_id=chunk_id))
        # Exponential moving average: recent performance dominates, but one
        # fluke does not erase an established understanding.
        entry.score = (0.6 * entry.score + 0.4 * score) if entry.attempts else score
        entry.attempts += 1
        entry.last_seen = time.time()
        entry.topic = topic or entry.topic or chunk_id
        if entry.attempts >= 2 and entry.score >= 0.85:
            entry.mastered = True
            if key not in self.data.setdefault("mastered", []):
                self.data["mastered"].append(key)
        elif score < 0.5:
            entry.mastered = False
            if key in self.data.get("mastered", []):
                self.data["mastered"].remove(key)
        if note:
            entry.note = note  # informational; not part of the dataclass contract
        gaps[key] = entry.to_dict()
        return entry

    def weak_spots(self, k: int = 3) -> list[dict]:
        gaps = [GapEntry.from_dict(g) for g in self.data.get("gaps", {}).values()]
        open_gaps = [g for g in gaps if not g.mastered]
        open_gaps.sort(key=lambda g: (g.score, -g.attempts))
        return [g.to_dict() for g in open_gaps[:k]]

    def due_for_review(self, after_turns: int = 4) -> Optional[dict]:
        """The weak spot that should be circled back to now, or None.

        "Later in the conversation" is not random: a gap becomes due once at
        least `after_turns` exchanges have happened since it was last probed, so
        it is genuinely revisited rather than immediately re-asked.
        """
        now = self.turns()
        for gap in self.weak_spots(5):
            last = self._last_turn_for(gap["chunk_id"])
            if gap["attempts"] >= 3 and gap["score"] >= 0.6:
                continue
            if last is None or now - last >= after_turns:
                return gap
        return None

    def _last_turn_for(self, chunk_id: str) -> Optional[int]:
        for i in range(len(self.data.get("history", [])) - 1, -1, -1):
            if self.data["history"][i].get("chunk_id") == chunk_id:
                return i
        return None

    # citations ───────────────────────────────────────────────────────────────
    def citations(self, texts: list[str]) -> list[dict]:
        """Resolve a list of `source_ref` strings into the HUD's citation chips."""
        out = []
        for ref in texts:
            ref = (ref or "").strip()
            if not ref:
                continue
            token = ref if ref.startswith("[") else f"[{ref}]"
            m = re.match(r"\[p\.?(\d+)(?:\s*[›>]\s*([^\]]+))?\]", token)
            if m:
                page = int(m.group(1))
                label = f"p.{page}" + (f" › {m.group(2).strip()}" if m.group(2) else "")
                out.append({"ref": token, "page": page, "label": label,
                            "doc_id": self.doc_id})
            else:
                out.append({"ref": token, "page": int(self.position.get("page", 0) or 0),
                            "label": ref, "doc_id": self.doc_id})
        return out

    # diagrams ────────────────────────────────────────────────────────────────
    def store_diagram(self, spec: dict, title: str = "", kind: str = "") -> dict:
        diagrams = self.data.setdefault("diagrams", [])
        entry = {
            "diagram_id": f"d{len(diagrams) + 1}",
            "kind": kind or spec.get("kind", "svg"),
            "title": title or spec.get("title", ""),
            "created_at": time.time(),
            "chunk_id": self.position.get("chunk_id", ""),
            "page": self.position.get("page", 0),
            "spec": spec,
        }
        diagrams.append(entry)
        self.data["diagrams"] = diagrams[-40:]
        self.save()
        return entry

    # cards & quiz ────────────────────────────────────────────────────────────
    def add_cards(self, cards: list[dict], replace: bool = False) -> list[dict]:
        clean = []
        for card in cards:
            q = str(card.get("q") or card.get("question") or "").strip()
            a = str(card.get("a") or card.get("answer") or "").strip()
            if not q or not a:
                continue
            clean.append({
                "q": q, "a": a,
                "topic": str(card.get("topic") or self.position.get("heading", "")),
                "page": int(card.get("page") or self.position.get("page", 0) or 0),
                "source": str(card.get("source") or ""),
            })
        current = [] if replace else self.data.get("cards", [])
        self.data["cards"] = (current + clean)[-200:]
        self.save()
        return clean

    def add_quiz(self, questions: list[dict]) -> list[dict]:
        clean = []
        for q in questions:
            stem = str(q.get("q") or q.get("question") or "").strip()
            if not stem:
                continue
            options = [str(o).strip() for o in (q.get("options") or []) if str(o).strip()]
            answer = str(q.get("answer") or "").strip()
            if options and answer and answer not in options:
                # An index is as common as a letter/string; normalize to text.
                if answer.isdigit() and 0 <= int(answer) < len(options):
                    answer = options[int(answer)]
                elif len(answer) == 1 and answer.upper() in "ABCDE":
                    idx = "ABCDE".index(answer.upper())
                    if idx < len(options):
                        answer = options[idx]
            clean.append({
                "q": stem, "options": options, "answer": answer,
                "topic": str(q.get("topic") or self.position.get("heading", "")),
                "page": int(q.get("page") or self.position.get("page", 0) or 0),
                "source": str(q.get("source") or ""),
            })
        self.data["quiz"] = clean
        self.data["quiz_answers"] = []
        self.save()
        return clean

    def grade_quiz(self, answers: list[str]) -> dict:
        quiz = self.data.get("quiz", [])
        if not quiz:
            return {"error": "No quiz is active in this session."}
        results = []
        correct = 0
        for i, item in enumerate(quiz):
            given = answers[i].strip() if i < len(answers) and answers[i] is not None else ""
            ok = _same_answer(given, item.get("answer", ""), item.get("options") or [])
            correct += 1 if ok else 0
            results.append({"q": item["q"], "given": given,
                            "expected": item.get("answer", ""), "correct": ok})
            topic = item.get("topic", "")
            self.update_gap(topic or item["q"][:40],
                            self._chunk_for_page(item.get("page", 0)),
                            1.0 if ok else 0.0)
        for r in results:
            self.data.setdefault("quiz_answers", []).append(r)
        score = correct / len(quiz)
        self.record_score(score, topic="quiz", chunk_id=self.position.get("chunk_id", ""))
        self.save()
        return {"score": round(score, 3), "correct": correct, "total": len(quiz),
                "results": results, "difficulty": self.difficulty}

    def _chunk_for_page(self, page: int) -> str:
        if not page:
            return self.position.get("chunk_id", "")
        hit = index.chunk_at_page(self.doc_id, page)
        return hit["chunk_id"] if hit else self.position.get("chunk_id", "")


def _same_answer(given: str, expected: str, options: list[str]) -> bool:
    g = re.sub(r"[^a-z0-9 ]", "", (given or "").lower()).strip()
    e = re.sub(r"[^a-z0-9 ]", "", (expected or "").lower()).strip()
    if not g or not e:
        return False
    if g == e:
        return True
    if len(g) == 1 and len(options) > 1:
        letters = "abcdefghij"
        if g in letters:
            idx = letters.index(g)
            if idx < len(options):
                return re.sub(r"[^a-z0-9 ]", "", options[idx].lower()).strip() == e
    if len(g) == 1 and g.isdigit() and int(g) < len(options):
        return re.sub(r"[^a-z0-9 ]", "", options[int(g)].lower()).strip() == e
    return e in g or g in e


# ── teaching briefs ──────────────────────────────────────────────────────────


def citation_for(chunk: dict) -> str:
    page = chunk.get("page_start") or 0
    heading = (chunk.get("heading") or "").strip()
    heading = re.sub(r"\s+", " ", heading)[:48]
    return f"[p.{page} › {heading}]" if heading else f"[p.{page}]"


def teach_brief(session: Session, query: str = "", focused: bool = False) -> dict:
    """Build the contract for the next teaching turn.

    Returns a dict rather than prose so the caller can (a) hand `brief` to the
    model as an instruction, (b) push `chunk` to the HUD, and (c) keep
    `citation` attached to the answer. Every field is derived from state the
    session already owns; nothing here calls a model.
    """
    topic = query.strip()
    chunks = index.search(session.doc_id, topic, k=2) if topic else []
    chunk = chunks[0] if chunks else session.current_chunk()
    if not chunk:
        return {"error": "This document has no indexed text yet."}
    if topic and chunks:
        session.set_position(chunk)
    if focused:
        # A focus request must not silently move the reader; the position is
        # only re-anchored to the passage actually being discussed.
        session.set_position(chunk)

    level_name, level_rule = session.register()
    cite = citation_for(chunk)
    excerpt = _excerpt(chunk.get("text", ""), 1200)
    gap = session.due_for_review()
    gap_note = ""
    if gap and gap.get("chunk_id") != session.position.get("chunk_id"):
        gap_chunk = None
        for ch in store.load_chunks(session.doc_id):
            if ch["chunk_id"] == gap.get("chunk_id"):
                gap_chunk = ch
                break
        if gap_chunk:
            gap_note = (
                f"\n[REVIEW DUE] Earlier the student struggled with "
                f"'{gap.get('topic', '')}' from {citation_for(gap_chunk)}. Ask ONE quick "
                f"callback question about it after the current point, phrased from "
                f"first principles."
            )

    brief = (
        f"STUDY BRIEF — register {level_name} ({session.difficulty}/5).\n"
        f"SOURCE EXCERPT ({cite}):\n{excerpt}\n\n"
        f"DO THIS: {level_rule} Teach ONE idea from the excerpt in one short "
        f"snippet. Then {_CHECK_IN.get(session.difficulty, _CHECK_IN[3])} "
        f"Stop there and wait for the answer. Do not continue into the next idea "
        f"until they answer. If they ask to go deeper, deepen the SAME idea instead "
        f"of moving on."
        f"{gap_note}\n"
        f"CITE EVERY FACTUAL SENTENCE you state with {cite} or another [p.N] from "
        f"the source. Do not state anything the excerpt does not support. If the "
        f"excerpt is insufficient, say so and offer to search the document."
    )
    return {
        "brief": brief,
        "chunk": {k: chunk.get(k) for k in ("chunk_id", "heading", "page_start", "page_end")},
        "citation": cite,
        "page": chunk.get("page_start", 0),
        "register": level_name,
        "difficulty": session.difficulty,
        "gap": gap,
        "query": topic,
    }


def _excerpt(text: str, limit: int) -> str:
    text = re.sub(r"\[p\.\d+\]", "", text or "")
    text = re.sub(r"<!--.*?-->", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    end = max(cut.rfind(". "), cut.rfind("; "))
    return cut[: end + 1] if end > limit * 0.6 else cut + "…"


def probe_brief(session: Session, chunk: dict, score: float = 0.5,
                 answer: str = "") -> dict:
    """The reinforcement turn: a wrong/partial answer is re-explained differently."""
    level_name, _ = session.register()
    cite = citation_for(chunk)
    if score >= 0.8:
        move = (f"CONFIRM and extend by one step past the current idea. Then ask the "
                f"next check-in question.")
    elif score >= 0.5:
        move = (f"THEY PARTLY GOT IT. Name precisely what is missing (one clause), "
                f"re-explain ONLY that clause a different way, then ask a simpler "
                f"check-in question.")
    else:
        move = (f"THEY DID NOT GET IT. Do not repeat the same explanation. Drop one "
                f"register level and use a different analogy or a concrete example, "
                f"then ask a yes/no or two-choice question.")
    brief = (
        f"STUDY BRIEF — register {level_name} ({session.difficulty}/5).\n"
        f"STUDENT ANSWER: {(answer or '').strip()[:400]}\n"
        f"SCORE: {score:.2f}\n"
        f"SOURCE ({cite}):\n{_excerpt(chunk.get('text', ''), 900)}\n\n"
        f"{move} Cite every factual sentence with {cite}."
    )
    return {"brief": brief, "citation": cite, "score": round(score, 3),
            "difficulty": session.difficulty}


# ── grading ──────────────────────────────────────────────────────────────────


def grade(answer: str, expected_terms: list[str] | None = None,
          chunk_text: str = "") -> tuple[float, str]:
    """Heuristic 0–1 score of a free-text answer, plus why.

    Deliberately transparent: a student who says "I don't know" scores 0, an
    answer that reproduces the key terms scores high, "because/so/which means"
    reasoning adds, a confidently wrong short answer does not. This is a signal
    for pacing, not an exam grade, and the caller may override it with a
    model judgement — but the session state is always updated from *something*
    numeric rather than from the model's adjective.
    """
    text = (answer or "").strip()
    low = text.lower()
    if not text:
        return 0.0, "empty answer"
    if any(h in low for h in _WEAK_HINTS) and len(text) < 120:
        return 0.1, "student reported not understanding"

    terms = [t.lower() for t in (expected_terms or []) if t]
    if not terms and chunk_text:
        from core.features.studying.ingest import _tokens
        counts = {}
        for tok in _tokens(chunk_text):
            counts[tok] = counts.get(tok, 0) + 1
        terms = [t for t, c in sorted(counts.items(), key=lambda p: -p[1])[:25]]
    hits = sum(1 for t in terms if t in low)
    coverage = hits / len(terms) if terms else 0.0

    words = len(low.split())
    score = 0.15 + 0.55 * coverage
    if words < 3:
        score = min(score, 0.3)
    if any(h in low for h in _STRONG_HINTS):
        score += 0.15
    if words >= 12:
        score += 0.1
    if "?" in text and words < 6:
        score = min(score, 0.35)   # a clarifying question is not an answer
    score = max(0.0, min(1.0, score))
    return score, f"covered {hits}/{len(terms)} key term(s), {words} word(s)"


# ── exports ──────────────────────────────────────────────────────────────────


def export_cards_markdown(session: Session, doc_title: str = "") -> Path:
    store.ensure_dirs()
    cards = session.data.get("cards", [])
    lines = [f"# Flashcards — {doc_title or session.doc_id}", ""]
    for i, card in enumerate(cards, start=1):
        lines.append(f"## {i}. {card['q']}")
        lines.append("")
        lines.append(card["a"])
        meta = " · ".join(x for x in (card.get("topic", ""),
                                      f"p.{card['page']}" if card.get("page") else "") if x)
        if meta:
            lines.append("")
            lines.append(f"_{meta}_")
        lines.append("")
    path = store.EXPORTS / f"flashcards-{session.id}.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def export_cards_csv(session: Session) -> Path:
    """Anki import format: front,back,tags. Tab-safe quoting via the csv module."""
    import csv
    store.ensure_dirs()
    path = store.EXPORTS / f"anki-{session.id}.csv"
    with open(path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh, quoting=csv.QUOTE_ALL)
        writer.writerow(["Front", "Back", "Tags"])
        for card in session.data.get("cards", []):
            tags = " ".join(
                re.sub(r"\s+", "_", str(card.get(k, "")).strip())[:40]
                for k in ("topic",) if str(card.get(k, "")).strip()
            )
            back = card["a"]
            if card.get("source"):
                back = f"{back}\n\nSource: {card['source']}"
            writer.writerow([card["q"], back, tags or "jarvis_study"])
    return path


def export_session_markdown(session: Session, doc_title: str = "") -> Path:
    store.ensure_dirs()
    lines = [
        f"# Study session — {doc_title or session.doc_id}",
        "",
        f"- Session: `{session.id}`",
        f"- Register reached: {session.register()[0]} ({session.difficulty}/5)",
        f"- Turns: {session.turns()}",
        f"- Position: p.{session.position.get('page', '?')} — {session.position.get('heading', '')}",
        "",
        "## Weak spots",
    ]
    gaps = session.weak_spots(10)
    lines += [f"- {g['topic']} ({g['score']:.2f}, {g['attempts']} attempt(s))" for g in gaps] or ["- None recorded"]
    lines += ["", "## Transcript", ""]
    for turn in session.data.get("history", []):
        if turn.get("kind") == "mark":
            lines.append(f"> 📍 Bookmark — p.{turn.get('page')} {turn.get('text', '')}")
            continue
        who = "Student" if turn.get("role") == "user" else "JARVIS"
        lines.append(f"**{who}:** {turn.get('text', '')}")
        lines.append("")
    path = store.EXPORTS / f"session-{session.id}.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    return path
