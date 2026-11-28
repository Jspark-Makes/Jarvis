"""
core/undo.py — one shared undo stack for every action that changes state.

WHAT CHANGED IN PHASE 2
    The stack used to be ten closures in RAM: it died with the process, it could
    not describe an operation after the fact, and a single command that moved
    forty files pushed forty separate entries the user had to unwind one at a
    time.

    The stack is now a VIEW over `core/journal.py`, which writes every change to
    disk before it is reported as done. Consequences:

      * "undo" still works after a restart, because the record is on disk and
        names the two paths rather than holding a closure;
      * a multi-file change shares one group id, so it reverses as one operation;
      * the history can be shown, not just popped.

    The public functions (`push_undo`, `undo_last`, `history`, `peek`,
    `can_undo`, `clear`, `register_irreversible`, `MAX_DEPTH`) keep their exact
    signatures, because 40+ call sites use them and rewriting all of them would
    be a change with no user-visible benefit.

HOW AN ACTION OPTS IN
    Two styles, both supported:

    1. Existing callers, unchanged — a closure:

        old = volume_get()
        volume_set(new)
        push_undo(f"volume → {new}%", lambda: volume_set(old))

       The closure is held in this process (so undo is instant) AND its
       description is journalled (so the history survives a restart). The
       closure is what re-runs; the journal says what happened.

    2. Durable callers — data only, so undo genuinely survives a restart:

        push_undo("moved report.pdf to Documents",
                  None, kind="file_move",
                  undo={"src": str(a), "dst": str(b)})

       `undo_last()` knows how to replay the built-in kinds (file_move,
       file_write, setting) from their data alone. A custom kind with no
       closure is reported as not reversible in this session rather than
       pretending.

COST
    One small file append per change: microseconds, on a lock, never fatal.
"""
from __future__ import annotations

import logging
import os
import shutil
import threading
import time
import uuid
from pathlib import Path
from typing import Callable, Optional

from core import journal

# How many reversible operations the model can see and walk back. The journal
# keeps everything; this is the depth exposed to "undo" one at a time.
MAX_DEPTH = 10
_log = logging.getLogger(__name__)

# Closures for THIS process, keyed by journal entry id. A restart empties it;
# the durable kinds below still reverse correctly from their recorded data.
_closures: dict[str, Callable[[], str]] = {}
_lock = threading.RLock()

# The undo STACK is scoped to this run, not to the journal file.
#
# Why: `journal.read()` returns everything ever written — useful for the
# history panel, wrong for "undo the last thing", which must mean the last thing
# done in THIS session. Without this scope, reopening the app and saying "undo"
# would silently operate on a change from days ago (or, worse, on whatever a
# previous run left behind), because the oldest journal entries are the ones the
# 10-deep window drops first.
SESSION_ID = uuid.uuid4().hex[:8]
_SESSION_STARTED_AT = time.time()


def _session_entries(limit: int = MAX_DEPTH) -> list[journal.Entry]:
    """Undoable entries written by THIS run, newest first."""
    entries = [e for e in journal.read(include_undone=False)
               if e.reversible and e.at >= _SESSION_STARTED_AT]
    return entries[:max(1, limit)]


def simulate_restart(for_tests_only: bool = False) -> None:
    """Pretend this process just started, for the restart tests.

    Guarded by a flag so it cannot be reached by accident from tool code: a
    no-op unless passed True, and nothing under actions/ or plugins/ calls it.
    """
    global _SESSION_STARTED_AT
    if not for_tests_only:
        return
    with _lock:
        _closures.clear()
        _SESSION_STARTED_AT = time.time() + 0.001


def _current_process_entries() -> list[journal.Entry]:
    return _session_entries(MAX_DEPTH)


def push_undo(label: str, undo_fn: Optional[Callable[[], str]] = None, *,
              kind: str = "custom", undo: dict | None = None,
              detail: str = "", group_id: str = "") -> None:
    """Record that `label` just happened and how to reverse it.

    Never raises: a broken undo registration must not take down the action that
    actually succeeded.
    """
    if undo_fn is not None and not callable(undo_fn):
        undo_fn = None
    try:
        entry = journal.record(
            kind=kind,
            label=str(label)[:120],
            undo=undo or {},
            reversible=True,
            detail=detail,
            group_id=group_id or None,
        )
        if undo_fn is not None:
            with _lock:
                _closures[entry.id] = undo_fn
                # Bound the in-memory map; the journal is the real history, so
                # dropping an old closure only costs the instant path.
                while len(_closures) > MAX_DEPTH * 4:
                    _closures.pop(next(iter(_closures)), None)
    except Exception as e:                                  # pragma: no cover
        _log.warning("undo push failed: %s", e)


def register_irreversible(label: str, *, kind: str = "irreversible",
                          detail: str = "") -> None:
    """Record a confirmed operation that cannot be reversed.

    It still goes in the journal: "I shut the machine down at 14:02" is exactly
    the kind of thing a person needs to be able to look up afterwards, even
    though nothing can take it back.
    """
    try:
        journal.record(kind=kind, label=str(label)[:120], reversible=False,
                       detail=detail)
        _log.warning("Confirmed irreversible operation: %s", str(label)[:120])
    except Exception as e:                                  # pragma: no cover
        _log.warning("irreversible registration failed: %s", e)


# ── Replay for durable kinds ────────────────────────────────────────────────

def _restore_file_move(data: dict) -> str:
    src = Path(str(data.get("src") or ""))
    dst = Path(str(data.get("dst") or ""))
    if not src or not dst:
        raise ValueError("recorded move is missing a path")
    if not dst.exists():
        raise FileNotFoundError(f"{dst.name} is no longer where it was moved to")
    src.parent.mkdir(parents=True, exist_ok=True)
    if src.exists():
        raise FileExistsError(f"{src} already exists — not overwriting it")
    shutil.move(str(dst), str(src))
    return f"{src.name} is back in {src.parent.name}."


def _restore_file_write(data: dict) -> str:
    path = Path(str(data.get("path") or ""))
    if not path:
        raise ValueError("recorded write is missing a path")
    if data.get("existed"):
        content = str(data.get("previous") or "")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return f"Restored the previous contents of {path.name}."
    if path.exists():
        os.remove(path)
    return f"Removed {path.name}, which did not exist before."


def _restore_file_move_many(data: dict) -> str:
    """Reverse a batch (e.g. "organise desktop") from recorded data alone.

    Best-effort and honest: each move is attempted, and the count and the
    failures are reported rather than claiming a clean reversal. Empty folders
    the batch created are removed only while still empty, so anything the user
    put there since is left untouched.
    """
    moves = data.get("moves")
    if not isinstance(moves, list):
        raise ValueError("recorded batch is missing its move list")
    restored = 0
    failures: list[str] = []
    for pair in moves:
        try:
            src, dst = Path(str(pair[0])), Path(str(pair[1]))
        except Exception:
            failures.append("unreadable entry")
            continue
        try:
            if not dst.exists():
                failures.append(f"{dst.name} is gone")
                continue
            if src.exists():
                failures.append(f"{src.name} is already back")
                continue
            src.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(dst), str(src))
            restored += 1
        except Exception as exc:
            failures.append(f"{dst.name}: {exc}")

    for folder in {Path(str(p[1])).parent for p in moves if isinstance(p, (list, tuple)) and len(p) == 2}:
        try:
            if folder.exists() and folder.is_dir() and not any(folder.iterdir()):
                folder.rmdir()
        except Exception:
            pass

    if failures:
        raise RuntimeError(f"{restored} restored; " + "; ".join(failures[:3]))
    return f"{restored} file(s) put back."


def _restore_setting(data: dict) -> str:
    from actions import computer_settings as cs
    name = str(data.get("name") or "")
    value = data.get("value")
    restore = getattr(cs, "_restore_setting", None)
    if callable(restore):
        return restore(name, value)
    raise ValueError(f"no restorer for setting {name!r}")


_REPLAYERS: dict[str, Callable[[dict], str]] = {
    "file_move": _restore_file_move,
    "file_move_many": _restore_file_move_many,
    "file_write": _restore_file_write,
    "setting": _restore_setting,
}


def _reverse(entry: journal.Entry) -> str:
    with _lock:
        closure = _closures.pop(entry.id, None)
    if closure is not None:
        return closure() or ""
    replayer = _REPLAYERS.get(entry.kind)
    if replayer is not None:
        return replayer(entry.undo)
    raise ValueError(
        f"'{entry.label}' was recorded by an earlier session and its reversal "
        "data is not something this version can replay"
    )


def can_undo() -> bool:
    return bool(_current_process_entries())


def peek() -> str:
    """Label of the operation that `undo_last()` would reverse, or ''."""
    entries = _current_process_entries()
    return entries[0].label if entries else ""


def history(limit: int = MAX_DEPTH) -> list[str]:
    """Labels of what this session can still undo, most recent first.

    Scoped to the session on purpose: these are the items `undo` will actually
    reverse. The full record — including earlier runs — is `journal_history()`.
    """
    return [e.label for e in _current_process_entries()[:max(1, limit)]]


def journal_history(limit: int = 50) -> list[dict]:
    """Everything on record, newest first, including earlier sessions."""
    return [
        {
            "id": e.id, "label": e.label, "kind": e.kind, "at": e.at,
            "group": e.group, "reversible": e.reversible,
            "undone": bool(e.undone_at),
            "this_session": e.at >= _SESSION_STARTED_AT,
        }
        for e in journal.read(limit=limit, include_undone=True)
    ]


def history_entries(limit: int = 50) -> list[dict]:
    """Structured history for the Undo panel, newest first (all sessions)."""
    rows = journal_history(limit=limit)
    for row in rows:
        row["replayable"] = bool(row["kind"] in _REPLAYERS or row["id"] in _closures)
    return rows


def undo_last(entry_id: str = "") -> str:
    """Reverse the most recent reversible operation.

    `entry_id` targets a specific journal record — that is how the Undo panel
    reverses something from an earlier session, which `undo_last()` on its own
    deliberately will not do.
    """
    if entry_id:
        entry = next((e for e in journal.read(include_undone=False)
                      if e.id == str(entry_id)), None)
        if entry is None:
            return "That change is not in the journal, so I cannot reverse it."
        if not entry.reversible:
            return f"'{entry.label}' was recorded as irreversible."
    else:
        entries = _current_process_entries()
        if not entries:
            return ("There is nothing to undo in this session. I only track things "
                    "I changed myself — files I moved or wrote, and settings I "
                    "adjusted. Earlier sessions are listed in the journal.")
        entry = entries[0]
    # Marked before running, so a failure cannot be retried forever against a
    # world that has already moved on.
    journal.mark_undone([entry.id])
    try:
        detail = _reverse(entry)
    except Exception as e:
        return f"Could not undo '{entry.label}': {e}"
    return f"Undone: {entry.label}." + (f" {detail}" if detail else "")


def undo_group(group_id: str = "", *, any_session: bool = False) -> str:
    """Reverse every member of one group, newest first.

    The whole point of grouping: one command, one undo. If a member cannot be
    reversed, the rest are still attempted — a half-restored desktop is better
    than refusing to restore any of it — and the failures are named.

    `any_session=True` reaches groups recorded by an earlier run. That is what
    the Undo panel offers under "earlier sessions", and it is opt-in because
    reverting last week's tidy-up is not what "undo" should mean by default.
    """
    target = group_id or journal.latest_group()
    members = journal.group_entries(target)
    if not any_session:
        members = [e for e in members if e.at >= _SESSION_STARTED_AT]
    if not members:
        return "That change is no longer in the journal, so I cannot reverse it."

    done = 0
    failures: list[str] = []
    for entry in reversed(members):
        journal.mark_undone([entry.id])
        try:
            _reverse(entry)
            done += 1
        except Exception as exc:
            failures.append(f"{entry.label}: {exc}")

    if not failures:
        return f"Undone: {members[0].label.split(' (')[0]} — {done} change(s) reversed."
    return (f"Reversed {done} of {len(members)} change(s) in that group. "
            f"Could not reverse: " + "; ".join(failures[:3]))


def clear() -> None:
    """Drop this process's in-memory closures.

    NOT tombstoning the journal, deliberately. `clear()` says "forget the fast
    in-memory path", not "this never happened": the records stay, and the kinds
    with a recorded reversal (file moves, writes, settings) remain reversible
    from the Undo panel. Tombstoning here would silently destroy the thing this
    whole module exists to preserve.

    The session stack empties itself because the session never has two starts —
    see SESSION_ID / _SESSION_STARTED_AT.
    """
    with _lock:
        _closures.clear()


def stats() -> dict:
    """For the HUD: depth of the undo stack plus journal totals."""
    info = journal.stats()
    info.update({"stack": len(_current_process_entries()),
                 "next": peek()})
    return info
