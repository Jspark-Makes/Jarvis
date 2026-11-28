"""
JARVIS plugin — Clipboard history with semantic search.

The current clipboard is already readable elsewhere in the app. What no assistant
keeps is the PAST: the invoice number you copied twenty minutes ago, the address
from a page you have since closed, the error text you copied to paste into a
chat. Once you copy the next thing, the previous one is gone.

This keeps a ring buffer of the last N copies, on disk, and lets you ask for one
back by describing it: "the link I copied from the flight page earlier". Matching
is local and lexical (no embeddings, no network) — the same cheap relevance
scoring the memory store uses, which is more than enough for a list this small.

HOW IT CAPTURES — deliberately passive
    A tiny background thread polls the OS clipboard a few times a second and
    records anything new. Polling, not hooks, because hooks are per-platform and
    fragile; a poll of a local string is cheap and works identically on Windows,
    macOS and Linux. The thread is a daemon and never touches the UI directly.

PRIVACY
    Everything stays in memory/clipboard_history.json on this machine. Nothing is
    uploaded. The store is bounded (default 100 entries) so it cannot grow into a
    permanent keystroke log, and it can be cleared on request.

UNDO
    "Copy it back" puts an old entry on the clipboard and pushes an undo entry,
    so undo restores what was on the clipboard before — the same reversible
    pattern the rest of the app uses.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
STORE_FILE = BASE_DIR / "memory" / "clipboard_history.json"

MAX_ENTRIES = 100          # ring-buffer size; the store cannot grow past this
POLL_SECS = 0.8            # how often the watcher checks the clipboard
MAX_TEXT = 4000            # don't store a pasted novel; keep it a clipboard, not an archive

PLUGIN = {
    "name": "clipboard_history",
    "description": (
        "Searches and restores things the user copied earlier (not just the "
        "current clipboard). Use for: 'the thing I copied from that invoice', "
        "'find what I copied about the flight', 'what did I copy earlier', "
        "'bring back the address I copied', 'put that link back on my clipboard', "
        "'show my clipboard history', 'clear my clipboard history'. "
        "Prefer this over any other tool when the user refers to a PAST copy."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": ["search", "list", "recall", "clear"],
                "description": (
                    "search: find past copies matching a description. "
                    "list: show the most recent copies. "
                    "recall: put the best match back on the clipboard. "
                    "clear: erase the stored history."
                ),
            },
            "query": {
                "type": "STRING",
                "description": (
                    "What to look for, in the user's own words — e.g. 'the invoice "
                    "number', 'that flight link'. Used by search and recall."
                ),
            },
            "index": {
                "type": "INTEGER",
                "description": "For recall: the 1-based number shown by list/search.",
            },
        },
        "required": [],
    },
}

_lock = threading.Lock()
_last_seen = {"text": ""}
_watcher_started = False


# ── storage ───────────────────

def _load() -> list:
    try:
        data = json.loads(STORE_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _save(entries: list) -> None:
    try:
        STORE_FILE.parent.mkdir(parents=True, exist_ok=True)
        STORE_FILE.write_text(
            json.dumps(entries[-MAX_ENTRIES:], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception:
        pass


def _push(text: str, source: str = "") -> None:
    """Record a new copy, ignoring duplicates of the immediately-previous entry."""
    text = (text or "").strip()
    if not text or len(text) > MAX_TEXT:
        return
    with _lock:
        entries = _load()
        if entries and entries[-1].get("text") == text:
            return
        entries.append({
            "text": text,
            "ts": time.time(),
            "source": source,
        })
        _save(entries)


# ── clipboard backends (per-OS, each optional) ────────────────────────────────

def _read_clipboard() -> str:
    try:
        import subprocess, sys
        if sys.platform == "win32":
            creation = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            out = subprocess.run(
                ["powershell", "-NoProfile", "-Command", "Get-Clipboard -Raw"],
                capture_output=True, text=True, timeout=3, creationflags=creation,
            )
            return out.stdout or ""
        if sys.platform == "darwin":
            out = subprocess.run(["pbpaste"], capture_output=True, text=True, timeout=3)
            return out.stdout or ""
        # Linux — try the common X/Wayland helpers in turn.
        for cmd in (["wl-paste", "-n"], ["xclip", "-selection", "clipboard", "-o"],
                    ["xsel", "--clipboard", "--output"]):
            try:
                out = subprocess.run(cmd, capture_output=True, text=True, timeout=3)
                if out.returncode == 0:
                    return out.stdout or ""
            except FileNotFoundError:
                continue
    except Exception:
        pass
    return ""


def _write_clipboard(text: str) -> bool:
    try:
        import subprocess, sys
        if sys.platform == "win32":
            creation = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            p = subprocess.run(
                ["powershell", "-NoProfile", "-Command", "Set-Clipboard -Value $input"],
                input=text, capture_output=True, text=True, timeout=5,
                creationflags=creation,
            )
            return p.returncode == 0
        if sys.platform == "darwin":
            p = subprocess.run(["pbcopy"], input=text, capture_output=True,
                               text=True, timeout=5)
            return p.returncode == 0
        for cmd in (["wl-copy"], ["xclip", "-selection", "clipboard"],
                    ["xsel", "--clipboard", "--input"]):
            try:
                p = subprocess.run(cmd, input=text, capture_output=True,
                                   text=True, timeout=5)
                return p.returncode == 0
            except FileNotFoundError:
                continue
    except Exception:
        pass
    return False


# ── background watcher ────────────────────────

def _watch_loop() -> None:
    while True:
        try:
            txt = _read_clipboard()
            if txt and txt != _last_seen["text"]:
                _last_seen["text"] = txt
                _push(txt)
        except Exception:
            pass
        time.sleep(POLL_SECS)


def _ensure_watcher() -> None:
    global _watcher_started
    if _watcher_started:
        return
    _watcher_started = True
    t = threading.Thread(target=_watch_loop, daemon=True, name="clipboard-watch")
    t.start()


# ── matching ──────────────────

def _score(query: str, entry: dict) -> int:
    """Cheap lexical relevance: word overlap + substring bonus. Local, instant."""
    q = (query or "").lower().strip()
    if not q:
        return 0
    text = entry.get("text", "").lower()
    score = 0
    if q in text:
        score += 10
    words = [w for w in q.replace("?", ").replace(",", ").split() if len(w) > 2]
    for w in words:
        if w in text:
            score += 3
    return score


def _matches(query: str, limit: int = 5) -> list:
    entries = _load()
    scored = [(e, _score(query, e)) for e in entries]
    hits = [(e, s) for e, s in scored if s > 0]
    hits.sort(key=lambda pair: (pair[1], pair[0].get("ts", 0)), reverse=True)
    if not hits:
        # Fall back to most-recent so "what did I copy" still answers something.
        return list(reversed(entries[-limit:]))
    return [e for e, _s in hits[:limit]]


def _snippet(text: str, n: int = 70) -> str:
    one = " ".join(text.split())
    return one if len(one) <= n else one[:n - 1] + "…"


def _when(ts: float) -> str:
    try:
        delta = time.time() - float(ts)
    except Exception:
        return "earlier"
    if delta < 90:
        return "just now"
    if delta < 3600:
        return f"{int(delta // 60)} min ago"
    if delta < 86400:
        return f"{int(delta // 3600)} h ago"
    return f"{int(delta // 86400)} d ago"


def _log(player, msg: str) -> None:
    if player:
        try:
            player.write_log(msg)
        except Exception:
            pass


# ── entry point ───────────────────────────────

def run(parameters: dict, player=None, session_memory=None) -> str:
    _ensure_watcher()

    action = (parameters.get("action") or "search").strip().lower()
    query = (parameters.get("query") or "").strip()

    if action == "clear":
        with _lock:
            _save([])
        return "Clipboard history cleared."

    if action == "list":
        entries = _load()[-5:]
        if not entries:
            return "I haven't captured anything yet — copy some text and it will show up here."
        lines = [f"{i}. {_snippet(e['text'])}  ({_when(e.get('ts', 0))})"
                 for i, e in enumerate(reversed(entries), 1)]
        return "Recent copies, newest first:\n" + "\n".join(lines)

    if action == "recall":
        entries = _load()
        index = parameters.get("index")
        chosen = None
        if isinstance(index, int) and 1 <= index <= len(entries):
            chosen = list(reversed(entries))[index - 1]
        else:
            hits = _matches(query, limit=1) if query else [entries[-1]] if entries else []
            chosen = hits[0] if hits else None
        if not chosen:
            return "I couldn't find a past copy matching that."
        # Reversible: remember what was on the clipboard so undo can restore it.
        previous = _read_clipboard()
        if not _write_clipboard(chosen["text"]):
            return "I found it, but could not write to the clipboard on this system."
        try:
            from core.undo import push_undo
            if previous:
                push_undo(
                    "clipboard -> restored earlier copy",
                    lambda prev=previous: (_write_clipboard(prev), "Clipboard restored.")[1],
                )
        except Exception:
            pass
        _log(player, f"SYS: Clipboard restored ({_snippet(chosen['text'], 40)}).")
        return f"Put it back on your clipboard: {_snippet(chosen['text'])}"

    # default: search
    if not query:
        return run({"action": "list"}, player=player)
    hits = _matches(query, limit=5)
    if not hits:
        return "I couldn't find anything you copied that matches that."
    lines = [f"{i}. {_snippet(e['text'])}  ({_when(e.get('ts', 0))})"
             for i, e in enumerate(hits, 1)]
    return "Here's what I found in your clipboard history:\n" + "\n".join(lines)
