"""The `studying` tool — one declared tool, many actions.

WHY ONE TOOL AND NOT TWELVE

    Every declared tool is a schema the model reads before it answers. Twelve
    course-shaped tools ("ingest_pdf", "teach_next", "make_diagram", …) crowd the
    decision space and the model starts choosing between near-synonyms mid-
    conversation. One tool with an explicit `action` enum reads like a menu and
    fails loudly ("unknown action") instead of subtly. It mirrors how
    `computer_settings`, `file_controller` and `disk_map` already work here.

WHAT THIS MODULE OWNS

    Argument validation, the active-session cache, the HUD push (panel payload)
    and the spoken result string. All the thinking lives in ingest/index/tutor/
    diagrams so it is testable without Qt or the Live session.

SESSION CACHE
    `_ACTIVE` maps a UI object to the session the user is currently in. Keyed by
    `id(player)` deliberately: STUDY STUDY is per-window state, and a second
    HUD (floating companion) must not inherit the first one's open textbook.
    The disk copy is the source of truth — the cache is just to avoid reading
    session.json on every turn, and `study_resume` always re-reads it.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Optional

from core.features.studying import diagrams, index, ingest, store, tutor

_ACTIVE: dict[int, tutor.Session] = {}
_LOCK = threading.Lock()

MAX_CARDS = 40
MAX_QUIZ = 20


# ── session binding ──────────────────────────────────────────────────────────


def _bind(player, session: tutor.Session) -> tutor.Session:
    with _LOCK:
        _ACTIVE[id(player)] = session
    return session


def get_session(player) -> Optional[tutor.Session]:
    with _LOCK:
        session = _ACTIVE.get(id(player))
    if session is not None:
        return session
    # Recover from disk: a restart or a second window must still find the
    # session that was interrupted, which is the whole point of persistence.
    restored = tutor.Session.latest()
    if restored is not None:
        return _bind(player, restored)
    return None


def _require(player) -> tuple[Optional[tutor.Session], str]:
    session = get_session(player)
    if session is None:
        return None, ("No study session is open. Open a PDF first — say: "
                      "'study this PDF: C:\\path\\book.pdf'.")
    return session, ""


def _document_of(session: tutor.Session) -> dict:
    return store.get_document(session.doc_id) or {"title": session.doc_id, "pages": 0}


def _push(player, action: str, **payload) -> None:
    try:
        if player is not None and hasattr(player, "study_push"):
            player.study_push(action, payload)
    except Exception as exc:  # a dead HUD must never break the tool
        print(f"[Study] HUD push failed: {exc}")


# ── actions ──────────────────────────────────────────────────────────────────


def _open(args: dict, player) -> str:
    target = str(args.get("pdf_path") or args.get("file") or "").strip()
    if not target:
        target = str(getattr(player, "current_file", "") or "").strip()
    if not target:
        return "Which PDF should I open? Give me the file path."
    path = Path(target).expanduser()
    if path.suffix.lower() != ".pdf":
        return f"Studying Mode expects a PDF; '{path.name}' is not one."
    if not path.is_file():
        # A doc that was ingested earlier can be reopened by id or title.
        found = store.find_document(target)
        if found:
            session = tutor.Session.create(found["doc_id"], difficulty=3)
            _bind(player, session)
            return _start_message(session, player)
        return f"I could not find '{path.name}'."

    try:
        _push(player, "status", text=f"Processing {path.name}…")
        result = ingest.ingest(
            path,
            title=str(args.get("title") or ""),
            progress=lambda msg: _push(player, "status", text=msg),
        )
    except ImportError:
        return "PyMuPDF is not installed, so I cannot read PDFs yet."
    except Exception as exc:
        return f"I could not process that PDF: {exc}"

    start_page = int(args.get("start_page") or 1)
    session = tutor.Session.create(result.doc_id, difficulty=int(args.get("difficulty") or 3),
                                   start_page=start_page)
    _bind(player, session)
    note = ""
    if result.ocr_pages:
        note = f" {len(result.ocr_pages)} scanned page(s) were OCR'd."
    if result.warnings:
        note += f" Note: {result.warnings[0]}"
    _push(player, "library", documents=store.list_documents())
    return _start_message(session, player) + note


def _start_message(session: tutor.Session, player) -> str:
    doc = _document_of(session)
    pos = session.position
    _push(player, "session", **_session_payload(session, doc))
    return (
        f"Opened '{doc.get('title', session.doc_id)}' — {doc.get('pages', 0)} pages, "
        f"{doc.get('chunks', 0)} study passages, {doc.get('assets', 0)} figures. "
        f"You are at page {pos.get('page', 1)}"
        + (f", section “{pos['heading']}”" if pos.get("heading") else "")
        + ". Say 'teach me' when you are ready, or ask about any topic in the book."
    )


def _open_existing(args: dict, player) -> str:
    ref = str(args.get("document") or args.get("pdf_path") or "").strip()
    if ref:
        doc = store.find_document(ref)
        if not doc:
            return f"I have no document matching '{ref}'. Say 'list my documents' to see the library."
    else:
        docs = store.list_documents()
        if not docs:
            return "The study library is empty. Open a PDF first."
        doc = docs[0]
    session = tutor.Session.create(doc["doc_id"], difficulty=int(args.get("difficulty") or 3),
                                   start_page=int(args.get("start_page") or 1))
    _bind(player, session)
    _push(player, "library", documents=store.list_documents())
    return _start_message(session, player)


def _library(args: dict, player) -> str:
    docs = store.list_documents()
    _push(player, "library", documents=docs)
    if not docs:
        return "The study library is empty."
    lines = [f"• {d['title']} — {d['pages']} pages, {d['chunks']} passages"
             for d in docs[:12]]
    return f"{len(docs)} document(s):\n" + "\n".join(lines)


def _teach(args: dict, player) -> str:
    session, err = _require(player)
    if err:
        return err
    query = str(args.get("topic") or "").strip()
    mode = str(args.get("mode") or "").strip().lower()
    if mode == "next":
        session.advance(1)
    brief = tutor.teach_brief(session, query, focused=bool(query))
    if brief.get("error"):
        return brief["error"]
    chunk = brief["chunk"]
    page = brief["page"]
    session.log_turn("system", brief["brief"][:600],
                     {"kind": "brief", "chunk_id": chunk["chunk_id"], "page": page})
    # _session_payload already carries register/difficulty/weak_spots; the
    # brief-specific fields are layered on top. (Passing them twice raised
    # "multiple values for keyword argument" on every teach call.)
    _push(player, "teach", **_session_payload(session, _document_of(session)),
          brief=brief["brief"], chunk=brief["chunk"], citation=brief["citation"],
          gap=brief.get("gap"), highlight=chunk["chunk_id"])
    return brief["brief"]


def _grade(args: dict, player) -> str:
    session, err = _require(player)
    if err:
        return err
    answer = str(args.get("answer") or args.get("student_answer") or "").strip()
    topic = str(args.get("topic") or "").strip()
    chunk = session.current_chunk()
    if chunk is None:
        return "There is no passage open to check an answer against."
    score, why = tutor.grade(answer, chunk_text=chunk.get("text", ""))
    # A model-supplied score is accepted only inside a narrow band around the
    # heuristic: it may sharpen the number, not overturn it, so a flattering
    # self-assessment cannot inflate the difficulty regulator.
    try:
        model_score = args.get("model_score")
        if model_score is not None:
            ms = max(0.0, min(1.0, float(model_score)))
            score = max(0.0, min(1.0, (score + ms * 2) / 3))
    except (TypeError, ValueError):
        pass
    level = session.record_score(score, topic=topic or chunk.get("heading", ""),
                                 chunk_id=chunk["chunk_id"], note=why)
    session.log_turn("user", answer, {"kind": "probe", "chunk_id": chunk["chunk_id"],
                                      "score": round(score, 2)})
    brief = tutor.probe_brief(session, chunk, score, answer)
    session.log_turn("system", brief["brief"][:600],
                     {"kind": "brief", "chunk_id": chunk["chunk_id"]})
    # Same duplicate-key fix as _teach: the payload helper already supplies
    # register/difficulty/weak_spots; layer the grade-specific fields on top.
    _push(player, "grade", score=round(score, 2), reason=why,
          brief=brief["brief"], citation=brief["citation"],
          **_session_payload(session, _document_of(session)))
    return brief["brief"]


def _dashboard(args: dict, player) -> str:
    session, err = _require(player)
    if err:
        return err
    payload = _session_payload(session, _document_of(session))
    _push(player, "session", **payload)
    gaps = session.weak_spots(5)
    name, _ = session.register()
    lines = [
        f"Register {name} ({session.difficulty}/5) · page {session.position.get('page', '?')} "
        f"of {payload['pages']}",
        f"Position: {session.position.get('heading') or '—'} "
        f"({payload['percent']:.0f}% through the book)",
        f"Turns this session: {session.turns()} · diagrams: {len(session.data.get('diagrams', []))} "
        f"· cards: {len(session.data.get('cards', []))}",
    ]
    if gaps:
        lines.append("Weak spots: " + "; ".join(
            f"{g['topic'] or g['chunk_id']} ({g['score']:.2f})" for g in gaps))
    else:
        lines.append("No weak spots recorded yet.")
    return "\n".join(lines)


def _position(args: dict, player) -> str:
    session, err = _require(player)
    if err:
        return err
    page = int(args.get("page") or 0)
    direction = str(args.get("direction") or "").strip().lower()
    steps = int(args.get("chunks") or 1)
    if page:
        pos = session.set_position(page=page)
        chunk = session.current_chunk()
    elif direction in ("next", "forward"):
        session.advance(abs(steps) or 1)
        chunk = session.current_chunk()
        pos = session.position
    elif direction in ("back", "previous", "prev"):
        session.advance(-(abs(steps) or 1))
        chunk = session.current_chunk()
        pos = session.position
    else:
        chunk, pos = session.current_chunk(), session.position
    if chunk is None:
        return "This document has no indexed passages."
    session.log_turn("system", f"[p.{pos.get('page')}]", {"kind": "moved",
                                                           "chunk_id": chunk["chunk_id"]})
    _push(player, "session", **_session_payload(session, _document_of(session)),
          highlight=chunk["chunk_id"], chunk=chunk)
    return (f"Moved to page {pos.get('page', '?')}"
            + (f", “{pos['heading']}”" if pos.get("heading") else "")
            + ". Say 'teach me' to continue from here.")


def _search(args: dict, player) -> str:
    session, err = _require(player)
    if err:
        return err
    query = str(args.get("query") or args.get("topic") or "").strip()
    if not query:
        return "What should I look for in the document?"
    hits = index.search(session.doc_id, query, k=int(args.get("limit") or 4),
                        min_page=int(args.get("min_page") or 0),
                        max_page=int(args.get("max_page") or 0))
    _push(player, "search", query=query, results=hits)
    if not hits:
        return f"I found nothing in this document about '{query}'."
    top = hits[0]
    return (f"Found {len(hits)} passage(s). Best match is "
            f"{tutor.citation_for(top)}:\n{top['text'][:600]}")


def _outline(args: dict, player) -> str:
    session, err = _require(player)
    if err:
        return err
    items = index.outline(session.doc_id)
    _push(player, "outline", items=items)
    if not items:
        return "This document has no headings I could detect."
    return f"{len(items)} sections:\n" + "\n".join(
        f"• p.{it['page']} {it['heading']}" for it in items[:40])


def _quote(args: dict, player) -> str:
    session, err = _require(player)
    if err:
        return err
    page = int(args.get("page") or 0)
    chunk_id = str(args.get("chunk_id") or "").strip()
    chunk = index.get_chunk(session.doc_id, chunk_id) if chunk_id else None
    if chunk is None and page:
        chunk = index.chunk_at_page(session.doc_id, page)
    if chunk is None:
        chunk = session.current_chunk()
    if chunk is None:
        return "I have no passage to quote."
    cite = tutor.citation_for(chunk)
    _push(player, "quote", chunk=chunk, citation=cite)
    return f"Quote from {cite}:\n{chunk.get('text', '')[:1200]}"


def _figures(args: dict, player) -> str:
    session, err = _require(player)
    if err:
        return err
    doc_id = session.doc_id
    page = int(args.get("page") or 0)
    hits = index.find_figures(doc_id, query=str(args.get("query") or ""), page=page)
    _push(player, "figures", figures=hits)
    if not hits:
        return "I did not find a catalogued figure for that."
    lines = [f"• p.{a['page']} {a['kind']} — {a.get('caption') or 'untitled'}"
             for a in hits[:10]]
    return f"{len(hits)} figure(s):\n" + "\n".join(lines)


def _show_figure(args: dict, player) -> str:
    session, err = _require(player)
    if err:
        return err
    asset_id = str(args.get("figure_id") or args.get("asset_id") or "").strip()
    page = int(args.get("page") or 0)
    assets = store.load_assets(session.doc_id)
    hit = None
    for asset in assets:
        if asset_id and asset.get("asset_id") == asset_id:
            hit = asset
            break
    if hit is None and page:
        for asset in assets:
            if int(asset.get("page", 0)) == page:
                hit = asset
                break
    if hit is None:
        return "I could not find that figure. Say 'list the figures' first."
    cid = index.chunk_at_page(session.doc_id, int(hit.get("page", 0)))
    _push(player, "figure", figure=hit, chunk=cid)
    session.log_turn("system", f"[p.{hit['page']} figure]", {"kind": "figure"})
    return (f"Figure from page {hit['page']} — {hit.get('caption') or hit.get('kind')} "
            f"is on screen. Ask me to walk through it.")


def _draw(args: dict, player) -> str:
    session, err = _require(player)
    if err:
        return err
    kind = str(args.get("kind") or "mermaid")
    result = diagrams.build_diagram(
        kind,
        code=str(args.get("code") or ""),
        tex=str(args.get("tex") or ""),
        title=str(args.get("title") or ""),
        caption=str(args.get("caption") or ""),
        explanation=str(args.get("explanation") or ""),
        display=bool(args.get("display", True)),
    )
    if not result.get("ok"):
        return f"I could not draw that: {result.get('error', 'unknown error')}"
    entry = session.store_diagram(result, title=str(args.get("title") or ""), kind=kind)
    _push(player, "diagram", diagram=result, diagram_id=entry["diagram_id"])
    nnodes = len(result.get("nodes") or [])
    steps = len(result.get("steps") or [])
    what = {"mermaid": "diagram", "svg": "drawing", "math": "formula",
            "sketch": "sketch"}.get(kind, "visual")
    tail = f" with {steps} step(s)" if steps else ""
    return (f"The {what} is on screen ({nnodes} node(s){tail}). "
            f"Say 'walk me through it' to step through it node by node.")


def _steps(args: dict, player) -> str:
    session, err = _require(player)
    if err:
        return err
    diagrams_list = session.data.get("diagrams", [])
    if not diagrams_list:
        return "There is no diagram in this session to walk through."
    entry = diagrams_list[-1]
    ident = str(args.get("diagram_id") or "").strip()
    if ident:
        for item in diagrams_list:
            if item.get("diagram_id") == ident:
                entry = item
                break
    spec = dict(entry.get("spec") or {})
    spec["steps"] = diagrams.build_steps(spec, str(args.get("explanation") or ""))
    _push(player, "steps", diagram=spec, diagram_id=entry.get("diagram_id"))
    if not spec["steps"]:
        return "That figure has no identifiable nodes to step through."
    return (f"{len(spec['steps'])} steps queued on screen. "
            f"Step 1 focuses “{spec['steps'][0]['label']}”: {spec['steps'][0]['say']}")


def _sketch_change(args: dict, player) -> str:
    session, err = _require(player)
    if err:
        return err
    code = str(args.get("code") or "").strip()
    if not code:
        return "I need the updated diagram code to change the sketch."
    kind = str(args.get("kind") or "mermaid")
    return _draw({**args, "kind": kind, "code": code}, player)


def _cards(args: dict, player) -> str:
    session, err = _require(player)
    if err:
        return err
    cards = session.add_cards(args.get("cards") or args.get("items") or [])
    if not cards:
        return "No usable question/answer pairs were supplied."
    fmt = str(args.get("format") or "both").lower()
    paths = []
    if fmt in ("markdown", "md", "both", "all"):
        paths.append(tutor.export_cards_markdown(session, _document_of(session).get("title", "")))
    if fmt in ("anki", "csv", "both", "all"):
        paths.append(tutor.export_cards_csv(session))
    _push(player, "cards", cards=session.data.get("cards", []),
          exports=[str(p) for p in paths])
    return (f"Added {len(cards)} flashcard(s); {len(session.data.get('cards', []))} in this session. "
            f"Exported to {', '.join(p.name for p in paths)}.")


def _quiz(args: dict, player) -> str:
    session, err = _require(player)
    if err:
        return err
    questions = session.add_quiz(args.get("questions") or args.get("items") or [])
    if not questions:
        return "No usable quiz questions were supplied."
    if args.get("answers"):
        result = session.grade_quiz([str(a) for a in args["answers"]])
        _push(player, "quiz_result", quiz=session.data.get("quiz", []), result=result,
              **_session_payload(session, _document_of(session)))
        return _quiz_result_message(result)
    _push(player, "quiz", quiz=questions)
    return (f"{len(questions)} question(s) are on screen. Answer them and I will "
            f"grade them and update your weak-spot profile.")


def _quiz_answer(args: dict, player) -> str:
    session, err = _require(player)
    if err:
        return err
    answers = args.get("answers") or []
    if isinstance(answers, str):
        answers = [a.strip() for a in answers.split("|")]
    result = session.grade_quiz([str(a) for a in answers])
    if result.get("error"):
        return result["error"]
    _push(player, "quiz_result", quiz=session.data.get("quiz", []), result=result,
          **_session_payload(session, _document_of(session)))
    return _quiz_result_message(result)


def _quiz_result_message(result: dict) -> str:
    wrong = [r for r in result["results"] if not r["correct"]]
    msg = f"You got {result['correct']} of {result['total']} right ({result['score'] * 100:.0f}%)."
    if wrong:
        msg += f" Worth revisiting: {', '.join(r['q'][:60] for r in wrong[:3])}."
    msg += f" Register is now {result['difficulty']}/5."
    return msg


def _export(args: dict, player) -> str:
    session, err = _require(player)
    if err:
        return err
    what = str(args.get("what") or "session").lower()
    doc_title = _document_of(session).get("title", "")
    if what in ("session", "transcript", "notes"):
        path = tutor.export_session_markdown(session, doc_title)
    elif what in ("cards", "flashcards", "anki"):
        path = tutor.export_cards_csv(session) if what == "anki" else tutor.export_cards_markdown(session, doc_title)
    else:
        return "Export 'session', 'cards' or 'anki'."
    _push(player, "export", path=str(path), what=what)
    return f"Exported to {path}."


def _save(args: dict, player) -> str:
    session = get_session(player)
    if session is None:
        return "There is no study session to save."
    session.mark(str(args.get("note") or ""))
    _push(player, "saved", **_session_payload(session, _document_of(session)))
    return (f"Saved. You are at page {session.position.get('page')} "
            f"with {session.turns()} turns of history — I will reopen exactly here.")


def _resume(args: dict, player) -> str:
    session = tutor.Session.latest()
    if session is None:
        return "There is no saved study session to resume."
    _bind(player, session)
    doc = _document_of(session)
    _push(player, "session", **_session_payload(session, doc))
    pos = session.position
    gaps = session.weak_spots(3)
    tail = ""
    if gaps:
        tail = " Weak spots on the list: " + ", ".join(
            (g["topic"] or g["chunk_id"]) for g in gaps) + "."
    return (f"Resumed '{doc.get('title', session.doc_id)}' at page {pos.get('page')}, "
            f"“{pos.get('heading') or '—'}”, turn {session.turns()} of the session.{tail}")


def _set_difficulty(args: dict, player) -> str:
    session, err = _require(player)
    if err:
        return err
    try:
        level = int(args.get("difficulty") or 0)
    except (TypeError, ValueError):
        level = 0
    if not 1 <= level <= 5:
        return "Difficulty must be 1 (ELI5) to 5 (postgraduate)."
    session.data["difficulty"] = level
    session.save()
    name, rule = session.register()
    _push(player, "session", **_session_payload(session, _document_of(session)))
    return f"Set to {name} ({level}/5) — {rule}"


def _status(args: dict, player) -> str:
    session = get_session(player)
    if session is None:
        return "No study session is open."
    doc = _document_of(session)
    return (f"'{doc.get('title')}' · page {session.position.get('page')} · "
            f"{session.register()[0]} ({session.difficulty}/5) · {session.turns()} turns")


# ── payload ──────────────────────────────────────────────────────────────────


def _session_payload(session: tutor.Session, doc: dict) -> dict:
    pos = session.position
    chunks = store.load_chunks(session.doc_id)
    pages = int(doc.get("pages") or 0)
    percent = round(100.0 * (pos.get("index", 0) + 1) / len(chunks), 1) if chunks else 0.0
    name, rule = session.register()
    return {
        "session_id": session.id,
        "doc_id": session.doc_id,
        "title": doc.get("title", session.doc_id),
        "pages": pages,
        "chunks": len(chunks),
        "position": dict(pos),
        "percent": percent,
        "register": name,
        "register_rule": rule,
        "difficulty": session.difficulty,
        "turns": session.turns(),
        "weak_spots": session.weak_spots(6),
        "difficulty_history": session.data.get("registers", [])[-5:],
        "recent_scores": [round(s, 2) for s in session.data.get("scores", [])[-8:]],
        "diagrams": [
            {"diagram_id": d.get("diagram_id"), "kind": d.get("kind"),
             "title": d.get("title", ""), "page": d.get("page", 0)}
            for d in session.data.get("diagrams", [])[-6:]
        ],
        "cards": session.data.get("cards", [])[-20:],
        "bookmarks": session.bookmarks()[-6:],
        "history": [
            {"role": h.get("role"), "text": str(h.get("text", ""))[:400],
             "kind": h.get("kind", ""), "page": h.get("page", 0)}
            for h in session.data.get("history", [])[-16:]
        ],
    }


# ── entry point ──────────────────────────────────────────────────────────────

_ACTIONS = {
    "open": _open,
    "open_document": _open_existing,
    "library": _library,
    "teach": _teach,
    "next": lambda a, p: _teach({**a, "mode": "next"}, p),
    "grade": _grade,
    "answer": _grade,
    "dashboard": _dashboard,
    "progress": _dashboard,
    "position": _position,
    "go_to_page": lambda a, p: _position({**a, "page": a.get("page") or a.get("start_page")}, p),
    "search": _search,
    "outline": _outline,
    "quote": _quote,
    "figures": _figures,
    "show_figure": _show_figure,
    "draw": _draw,
    "diagram": _draw,
    "steps": _steps,
    "walkthrough": _steps,
    "sketch_change": _sketch_change,
    "cards": _cards,
    "quiz": _quiz,
    "quiz_answer": _quiz_answer,
    "export": _export,
    "save": _save,
    "resume": _resume,
    "difficulty": _set_difficulty,
    "status": _status,
}

ACTIONS = sorted(_ACTIONS)


def run(args: dict, player=None) -> str:
    """Execute one `studying` action. Never raises: the caller voices a string."""
    action = str(args.get("action") or "").strip().lower().replace(" ", "_")
    fn = _ACTIONS.get(action)
    if fn is None:
        return (f"Unknown Studying Mode action '{action}'. "
                f"Use one of: {', '.join(ACTIONS)}.")
    try:
        return fn(args, player) or "Done."
    except FileNotFoundError as exc:
        return f"File not found: {exc}"
    except Exception as exc:  # pragma: no cover - defensive
        import traceback
        traceback.print_exc()
        return f"Studying Mode failed on '{action}': {exc}"
