"""On-disk layout for Studying Mode.

Everything a study session owns lives under `data/studying/`:

    data/studying/
        library.json                  every ingested document, keyed by doc_id
        <doc_id>/
            source.pdf                the file that was ingested
            document.md               the clean Markdown text
            meta.json                 title, pages, parser name, warnings
            chunks.json               semantic chunks (the retrieval unit)
            assets/                   extracted images/tables, catalogued by page
            assets.json               asset catalog (page, bbox, kind, caption)
        sessions/<session_id>/        a study session (see tutor.Session)
        exports/                      flashcards (.md) and Anki-ready CSV

Why JSON files and not a database: a study session is a few hundred KB of text,
it is read whole, and the user may want to inspect or hand-edit the extracted
Markdown. A database would add a migration path for no benefit at this size.
Every write is atomic (temp file + replace) so a crash mid-save cannot leave a
half-written index that breaks the next `study_open`.

Paths resolve from this file, not from CWD, exactly like the rest of the project
— JARVIS is launched from an arbitrary working directory at login.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Optional

from core.paths import USER_DATA_DIR

BASE_DIR = Path(__file__).resolve().parents[3]
ROOT = USER_DATA_DIR / "data" / "studying"
LIBRARY = ROOT / "library.json"
SESSIONS = ROOT / "sessions"
EXPORTS = ROOT / "exports"


def ensure_dirs() -> None:
    for path in (ROOT, SESSIONS, EXPORTS):
        path.mkdir(parents=True, exist_ok=True)


def atomic_write_json(path: Path, data: Any) -> None:
    """Write JSON atomically so a crash never leaves a truncated library.

    `os.replace` is atomic on Windows for same-volume paths, which is the only
    case here: the temp file is created in the destination directory.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def read_json(path: Path, default: Any = None) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return default if default is not None else {}


def new_id(prefix: str = "") -> str:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    return f"{prefix}{stamp}-{uuid.uuid4().hex[:6]}"


def doc_dir(doc_id: str) -> Path:
    return ROOT / doc_id


# ── library ──────────────────────────────────────────────────────────────────


def load_library() -> dict:
    lib = read_json(LIBRARY, {"documents": {}})
    if not isinstance(lib, dict):
        lib = {"documents": {}}
    lib.setdefault("documents", {})
    return lib


def save_library(lib: dict) -> None:
    ensure_dirs()
    atomic_write_json(LIBRARY, lib)


def upsert_document(record: dict) -> None:
    lib = load_library()
    lib["documents"][record["doc_id"]] = record
    save_library(lib)


def get_document(doc_id: str) -> Optional[dict]:
    return load_library()["documents"].get(doc_id)


def find_document(query: str) -> Optional[dict]:
    """Resolve a reference to a document.

    Accepts a doc_id, an exact title, a unique title substring, or a unique
    filename. Returns None when ambiguous or unknown rather than guessing —
    opening the wrong 600-page textbook is a worse failure than saying so.
    """
    q = (query or "").strip().lower()
    if not q:
        return None
    docs = load_library()["documents"]
    if q in docs:
        return docs[q]
    hits = [
        d for d in docs.values()
        if q == str(d.get("title", "")).lower()
        or q == str(d.get("filename", "")).lower()
    ]
    if len(hits) == 1:
        return hits[0]
    if not hits:
        hits = [
            d for d in docs.values()
            if q in str(d.get("title", "")).lower()
            or q in str(d.get("filename", "")).lower()
        ]
    return hits[0] if len(hits) == 1 else None


def list_documents() -> list[dict]:
    docs = list(load_library()["documents"].values())
    docs.sort(key=lambda d: d.get("added_at", 0), reverse=True)
    return docs


# ── generic per-document artefacts ───────────────────────────────────────────


def load_chunks(doc_id: str) -> list[dict]:
    return read_json(doc_dir(doc_id) / "chunks.json", {"chunks": []}).get("chunks", []) or []


def save_chunks(doc_id: str, chunks: list[dict]) -> None:
    atomic_write_json(doc_dir(doc_id) / "chunks.json", {"chunks": chunks})


def load_assets(doc_id: str) -> list[dict]:
    return read_json(doc_dir(doc_id) / "assets.json", {"assets": []}).get("assets", []) or []


def save_assets(doc_id: str, assets: list[dict]) -> None:
    atomic_write_json(doc_dir(doc_id) / "assets.json", {"assets": assets})


def load_markdown(doc_id: str) -> str:
    path = doc_dir(doc_id) / "document.md"
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def session_dir(session_id: str) -> Path:
    return SESSIONS / session_id
