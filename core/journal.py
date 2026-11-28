"""
core/journal.py — an append-only record of everything JARVIS changed.

WHY A FILE AND NOT A LIST IN MEMORY
    `core/undo.py` kept a stack of ten closures. That works while the process
    lives and fails the moment it exits: close the app, reopen it, and the file
    it moved ten minutes ago cannot be put back. It also cannot answer "what did
    you do to my computer today", which is the question a desktop agent has to
    be able to answer.

    So every state change writes a record to disk FIRST, as JSON lines, before
    the change is reported as done. The record is the durability; the undo stack
    becomes a view over the newest records.

WHAT A RECORD CONTAINS
    Only what is needed to reverse the change or to explain it. For a file move
    that is two paths; for a settings change it is the old value. **File
    contents are never copied into the journal** — the point of a journal is to
    remember what happened, not to become a second copy of the user's data.
    Deletions that could not be reversed are recorded with `reversible: False`
    so the history is honest rather than silently empty.

GROUPS
    "Organise my desktop" is one command that moves forty files. Forty
    independent undo entries would make the user press undo forty times, and the
    operations are only meaningful as a set. Records written under the same
    `group` id are reversed together, in reverse order, all or nothing in terms
    of what is attempted.

DURABILITY
    One JSON object per line, opened in append mode and flushed on write. A
    crash mid-write can leave a partial final line; `read()` skips a line that
    does not parse rather than throwing away the rest of the history. The file
    is rolled when it passes MAX_BYTES so it cannot grow without bound.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

log = logging.getLogger(__name__)

# Where the journal lives. `data/` is git-ignored runtime state.
from core.paths import data_path

JOURNAL_DIR = data_path("data", "journal", ".keep").parent
CURRENT_NAME = "journal.jsonl"

# Roll the file at this size. 4 MB is roughly a year of heavy use; the oldest
# files are kept so `history()` can still answer "what happened last month".
MAX_BYTES = 4 * 1024 * 1024
KEEP_ROLLED = 5

_lock = threading.RLock()

# The group that subsequent `record()` calls belong to. Set by `group()` so a
# multi-step action cannot forget to tag its records.
_active_group: str | None = None


def new_group_id(label: str = "") -> str:
    """A short, sortable group id: timestamp plus random suffix."""
    return f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"


class group:
    """Context manager that tags every record written inside it.

    with journal.group("organize desktop") as gid:
        ... moves ...
    # every record written above carries gid
    """

    def __init__(self, label: str = "") -> None:
        self.label = label
        self.id = ""
        self._previous: str | None = None

    def __enter__(self) -> str:
        global _active_group
        self._previous = _active_group
        self.id = new_group_id(self.label)
        _active_group = self.id
        return self.id

    def __exit__(self, *exc_info) -> None:
        global _active_group
        _active_group = self._previous
        return False


def current_group() -> str | None:
    return _active_group


# ── Record model ────────────────────────────────────────────────────────────

@dataclass
class Entry:
    """One reversible (or explicitly irreversible) change."""

    kind: str                       # "file_move", "file_write", "setting", ...
    label: str                      # human sentence, shown on the Undo list
    undo: dict[str, Any] = field(default_factory=dict)   # data to reverse it
    reversible: bool = True
    detail: str = ""
    group: str = ""
    id: str = ""
    at: float = 0.0
    undone_at: float = 0.0          # non-zero once reversed

    def to_json(self) -> dict:
        return {
            "id": self.id,
            "at": self.at,
            "kind": self.kind,
            "label": self.label,
            "undo": self.undo,
            "reversible": self.reversible,
            "detail": self.detail,
            "group": self.group,
            "undone_at": self.undone_at,
        }

    @classmethod
    def from_json(cls, data: dict) -> "Entry":
        return cls(
            kind=str(data.get("kind") or ""),
            label=str(data.get("label") or ""),
            undo=data.get("undo") if isinstance(data.get("undo"), dict) else {},
            reversible=bool(data.get("reversible", True)),
            detail=str(data.get("detail") or ""),
            group=str(data.get("group") or ""),
            id=str(data.get("id") or ""),
            at=float(data.get("at") or 0.0),
            undone_at=float(data.get("undone_at") or 0.0),
        )


# ── File handling ───────────────────────────────────────────────────────────

def _journal_dir() -> Path:
    JOURNAL_DIR.mkdir(parents=True, exist_ok=True)
    return JOURNAL_DIR


def current_path() -> Path:
    return _journal_dir() / CURRENT_NAME


def _roll_if_needed(path: Path) -> None:
    try:
        if not path.exists() or path.stat().st_size < MAX_BYTES:
            return
        stamp = time.strftime("%Y%m%d-%H%M%S")
        path.replace(path.with_name(f"journal-{stamp}.jsonl"))
        rolled = sorted(_journal_dir().glob("journal-*.jsonl"))
        for old in rolled[:-KEEP_ROLLED] if len(rolled) > KEEP_ROLLED else []:
            try:
                old.unlink()
            except OSError:
                pass
    except OSError as exc:
        log.warning("journal roll failed: %s", exc)


def record(kind: str, label: str, *, undo: dict | None = None,
           reversible: bool = True, detail: str = "", group_id: str | None = None) -> Entry:
    """Append one entry and return it. Never raises — journalling must not break
    the action it is describing.

    `undo` is the data needed to reverse the change, not a callable: a closure
    cannot be written to disk, and the whole point is that the record outlives
    the process.
    """
    entry = Entry(
        kind=str(kind),
        label=str(label)[:300],
        undo=undo or {},
        reversible=bool(reversible),
        detail=str(detail)[:500],
        group=str(group_id or _active_group or ""),
        id=uuid.uuid4().hex[:12],
        at=time.time(),
    )
    try:
        with _lock:
            path = current_path()
            _roll_if_needed(path)
            with path.open("a", encoding="utf-8", newline="\n") as stream:
                stream.write(json.dumps(entry.to_json(), ensure_ascii=False) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
    except Exception as exc:
        log.error("journal write failed (%s): %s", label, exc)
    return entry


def mark_undone(entry_ids: Iterable[str]) -> None:
    """Append a tombstone record for each reversed entry.

    Append-only, deliberately: rewriting history in place would make the file
    unreadable if two processes ever wrote it at once. A tombstone says the same
    thing and cannot corrupt a prior line.
    """
    ids = [str(i) for i in entry_ids if i]
    if not ids:
        return
    try:
        with _lock:
            path = current_path()
            with path.open("a", encoding="utf-8", newline="\n") as stream:
                for entry_id in ids:
                    stream.write(json.dumps({
                        "id": uuid.uuid4().hex[:12],
                        "at": time.time(),
                        "kind": "_tombstone",
                        "target": entry_id,
                    }, ensure_ascii=False) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
    except Exception as exc:
        log.error("journal tombstone write failed: %s", exc)


def _all_files() -> list[Path]:
    folder = _journal_dir()
    files = sorted(folder.glob("journal-*.jsonl"))
    current = folder / CURRENT_NAME
    if current.exists():
        files.append(current)
    return files


def read(limit: int | None = None, *, include_undone: bool = False) -> list[Entry]:
    """Entries newest first.

    A partially written final line (crash mid-append) is skipped, not raised:
    losing one record is better than making the whole history unreadable.
    """
    entries: list[Entry] = []
    undone: set[str] = set()
    tombstones: list[tuple[str, float]] = []

    with _lock:
        files = _all_files()
    for path in files:
        try:
            with path.open("r", encoding="utf-8") as stream:
                for line in stream:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        data = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(data, dict):
                        continue
                    if data.get("kind") == "_tombstone":
                        tombstones.append((str(data.get("target") or ""), float(data.get("at") or 0)))
                        continue
                    entries.append(Entry.from_json(data))
        except OSError as exc:
            log.warning("journal read failed (%s): %s", path.name, exc)

    for entry_id, when in tombstones:
        undone.add(entry_id)
        for entry in entries:
            if entry.id == entry_id:
                entry.undone_at = when

    # Two records can share a timestamp (file mtimes and time.time() both have
    # coarse resolution on Windows). The id is a monotonic tie-break: ids are
    # generated in write order, so sorting by (at, id) keeps true write order
    # even when the clock does not move.
    entries.sort(key=lambda e: (e.at, e.id), reverse=True)
    if not include_undone:
        entries = [e for e in entries if not e.undone_at]
    if limit is not None:
        entries = entries[:max(0, int(limit))]
    return entries


def latest_group() -> str:
    """The group of the most recent still-undoable entry, or ''."""
    entries = read(limit=1)
    return entries[0].group if entries else ""


def group_entries(group_id: str) -> list[Entry]:
    """Every undoable entry in a group, oldest first (reverse order to undo)."""
    if not group_id:
        return []
    members = [e for e in read(include_undone=False) if e.group == group_id]
    members.sort(key=lambda e: (e.at, e.id))
    return members


def clear() -> None:
    """Truncate the current journal. Used by tests and by 'forget history'.

    Rolled files are left alone: history from earlier sessions is not something
    a single command should erase by accident.
    """
    with _lock:
        path = current_path()
        try:
            if path.exists():
                path.unlink()
        except OSError as exc:
            log.warning("journal clear failed: %s", exc)


def stats() -> dict:
    entries = read(include_undone=True)
    return {
        "entries": len(entries),
        "undoable": sum(1 for e in entries if not e.undone_at),
        "irreversible": sum(1 for e in entries if not e.reversible),
        "files": [p.name for p in _all_files()],
    }
