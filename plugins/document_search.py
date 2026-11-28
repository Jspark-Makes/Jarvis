"""Offline document search for JARVIS.

Indexes text-bearing personal files locally and returns relevant excerpts. This
is a dependency-light RAG foundation: retrieval is local lexical scoring, while
JARVIS can use the returned excerpts as context for an answer.
"""
from __future__ import annotations

import json
import re
import threading
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
INDEX_FILE = BASE_DIR / "memory" / "document_index.json"
_ALLOWED = {".txt", ".md", ".rst", ".log", ".py", ".js", ".ts", ".json", ".csv", ".xml", ".yaml", ".yml"}
_MAX_FILE_BYTES = 2 * 1024 * 1024
_MAX_EXCERPT = 900
_lock = threading.RLock()

PLUGIN = {
    "name": "document_search",
    "description": (
        "Indexes and searches local text documents offline. Use when the user asks "
        "what their notes, code, markdown, logs, CSV, or JSON files say, or asks "
        "to find information across personal files. Never uploads document content."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": ["index", "search", "status", "clear"],
                "description": "index files, search indexed files, show status, or clear the index",
            },
            "query": {"type": "STRING", "description": "Words or question to search for"},
            "folder": {"type": "STRING", "description": "Optional folder to index; defaults to the project folder"},
        },
        "required": ["action"],
    },
}


def _load() -> list[dict]:
    try:
        data = json.loads(INDEX_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _save(entries: list[dict]) -> None:
    INDEX_FILE.parent.mkdir(parents=True, exist_ok=True)
    INDEX_FILE.write_text(json.dumps(entries, ensure_ascii=False), encoding="utf-8")


def _read_file(path: Path) -> str:
    try:
        if path.stat().st_size > _MAX_FILE_BYTES:
            return ""
        return path.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return ""


def _index(folder: str) -> int:
    root = Path(folder).expanduser() if folder else BASE_DIR
    if not root.is_dir():
        return 0
    entries: list[dict] = []
    for path in root.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in _ALLOWED:
            continue
        if any(part in {".git", "__pycache__", "node_modules", "webengine_cache"} for part in path.parts):
            continue
        text = _read_file(path)
        if text:
            entries.append({"path": str(path), "text": text[:200000]})
    with _lock:
        _save(entries)
    return len(entries)


def _tokens(value: str) -> set[str]:
    return {token for token in re.findall(r"[a-zA-Z0-9_]{2,}", value.lower())}


def _search(query: str) -> list[dict]:
    wanted = _tokens(query)
    if not wanted:
        return []
    results = []
    for entry in _load():
        text = entry.get("text", "")
        haystack = _tokens(text)
        score = len(wanted & haystack)
        if score <= 0:
            continue
        lowered = text.lower()
        position = min((lowered.find(word) for word in wanted if lowered.find(word) >= 0), default=0)
        start = max(0, position - 180)
        excerpt = " ".join(text[start:start + _MAX_EXCERPT].split())
        results.append({"score": score, "path": entry.get("path", ""), "excerpt": excerpt})
    return sorted(results, key=lambda item: item["score"], reverse=True)[:8]


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "search").lower().strip()
    if action == "index":
        count = _index(str(parameters.get("folder") or ""))
        return f"Indexed {count} local text files. Content remains on this machine."
    if action == "clear":
        with _lock:
            _save([])
        return "The local document index was cleared."
    if action == "status":
        return f"The local document index contains {len(_load())} files."
    if action == "search":
        results = _search(str(parameters.get("query") or ""))
        if not results:
            return "No indexed documents matched that query. Ask me to index a folder first."
        return "\n\n".join(
            f"[{item['score']}] {item['path']}\n{item['excerpt']}" for item in results
        )
    return f"Unknown document search action: {action}"
