"""Persist sanitized self-repair events in JARVIS's existing SQLite store."""
from __future__ import annotations

import threading
from typing import Any

from jarvis_core.memory.store import MemoryStore

_lock = threading.Lock()
_store: MemoryStore | None = None


def _db() -> MemoryStore:
    global _store
    with _lock:
        if _store is None:
            from core.paths import USER_DATA_DIR
            path = USER_DATA_DIR / "jarvis_core" / "data" / "jarvis_core.db"
            _store = MemoryStore(path)
        return _store


def record(event: dict[str, Any]) -> None:
    _db().record_repair_event(event)


def update(error_id: str, **fields: Any) -> bool:
    return _db().update_repair_event(error_id, **fields)


def list_events(limit: int = 200, *, status: str = "",
                severity: str = "") -> list[dict[str, Any]]:
    return _db().repair_history(limit, status=status, severity=severity)


def counts() -> dict[str, int]:
    return _db().repair_counts()


def delete(error_id: str = "") -> int:
    return _db().delete_repair_history(error_id)
