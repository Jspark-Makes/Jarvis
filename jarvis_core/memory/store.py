"""Persistent memory for the JARVIS core. SQLite, one file, inspectable.

WHAT IS STORED (one table per concern, all timestamped)

    conversations   every user turn and JARVIS reply (redacted)
    tool_runs       what tool ran, with what args, how it ended, how long
    agent_runs      which specialist agent ran, its task and result summary
    tasks           automation/repair plans and their status
    facts           durable user facts/preferences ("I prefer dark mode")
    provider_settings  which model each role should use (NO keys, ever)
    events          activity feed for the Activity History page

WHAT IS NOT STORED
    API keys or passwords. Text passes through `redact()` on the way in, and
    provider credentials live only in `.env` (see core/secrets.py).

CONCURRENCY
    The Qt UI polls these tables from worker threads while chats write to them.
    WAL mode + one connection per call + a short busy timeout is the pattern
    `intelligence/usage.py` already uses; this file follows it so there is one
    way of doing SQLite in the project, not two.

    EXCEPT for `:memory:`. Measured on the target interpreter: closing the last
    connection to an in-memory database destroys it, so the "one connection per
    call" pattern silently produced an empty store on the second call
    (`no such table: conversations`). In-memory mode therefore keeps ONE
    connection for the life of the object, behind a lock, and every session
    method reuses it. File-backed stores are unchanged.

DELETION
    Every table can be read, and `forget_*` methods delete by id or by scope, so
    the Memory page can honour "show me everything and let me delete it".
"""

from __future__ import annotations

import contextlib
import json
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator, Optional

from jarvis_core.memory.redact import redact

from core.paths import data_path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PATH = data_path("jarvis_core", "data", "jarvis_core.db")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    session   TEXT NOT NULL,
    ts        REAL NOT NULL,
    role      TEXT NOT NULL,
    content   TEXT NOT NULL,
    provider  TEXT NOT NULL DEFAULT '',
    model     TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS conv_session ON conversations(session, id);

CREATE TABLE IF NOT EXISTS tool_runs (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    ts        REAL NOT NULL,
    tool      TEXT NOT NULL,
    args      TEXT NOT NULL DEFAULT '{}',
    ok        INTEGER NOT NULL DEFAULT 1,
    level     INTEGER NOT NULL DEFAULT 1,
    result    TEXT NOT NULL DEFAULT '',
    error     TEXT NOT NULL DEFAULT '',
    ms        INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS tool_ts ON tool_runs(ts);

CREATE TABLE IF NOT EXISTS agent_runs (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    ts        REAL NOT NULL,
    agent     TEXT NOT NULL,
    task      TEXT NOT NULL,
    ok        INTEGER NOT NULL DEFAULT 1,
    summary   TEXT NOT NULL DEFAULT '',
    ms        INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS tasks (
    id        TEXT PRIMARY KEY,
    ts        REAL NOT NULL,
    kind      TEXT NOT NULL,
    title     TEXT NOT NULL,
    status    TEXT NOT NULL DEFAULT 'pending',
    detail    TEXT NOT NULL DEFAULT '',
    updated   REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS facts (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    ts        REAL NOT NULL,
    category  TEXT NOT NULL DEFAULT 'notes',
    key       TEXT NOT NULL,
    value     TEXT NOT NULL,
    source    TEXT NOT NULL DEFAULT 'user',
    UNIQUE(category, key)
);

CREATE TABLE IF NOT EXISTS provider_settings (
    role      TEXT PRIMARY KEY,
    provider  TEXT NOT NULL DEFAULT '',
    model     TEXT NOT NULL DEFAULT '',
    privacy   TEXT NOT NULL DEFAULT 'any',
    updated   REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    ts        REAL NOT NULL,
    kind      TEXT NOT NULL,
    text      TEXT NOT NULL,
    detail    TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS events_ts ON events(ts);

CREATE TABLE IF NOT EXISTS repair_history (
    error_id       TEXT PRIMARY KEY,
    ts             REAL NOT NULL,
    category       TEXT NOT NULL,
    severity       TEXT NOT NULL,
    component      TEXT NOT NULL,
    message        TEXT NOT NULL,
    diagnostics    TEXT NOT NULL DEFAULT '',
    status         TEXT NOT NULL DEFAULT 'detected',
    diagnosis      TEXT NOT NULL DEFAULT '',
    repair_plan    TEXT NOT NULL DEFAULT '',
    repair         TEXT NOT NULL DEFAULT '',
    tests          TEXT NOT NULL DEFAULT '[]',
    rollback       TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS repair_ts ON repair_history(ts);
CREATE INDEX IF NOT EXISTS repair_status ON repair_history(status);
"""


def _now() -> float:
    return time.time()


def _dumps(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, default=str, sort_keys=True)
    except Exception:
        return json.dumps({"repr": redact(repr(value))[:2000]})


@dataclass(frozen=True)
class ConversationTurn:
    role: str
    content: str
    provider: str = ""
    model: str = ""


@dataclass
class MemoryRecord:
    """A compact, JSON-safe row for the UI."""

    table: str
    id: Any
    ts: float
    fields: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        out = {"table": self.table, "id": self.id, "ts": self.ts}
        out.update(self.fields)
        return out


class MemoryStore:
    """All persistent state for jarvis_core. Safe to share across threads."""

    def __init__(self, path: Optional[str | Path] = None) -> None:
        self.path = Path(path) if path else DEFAULT_PATH
        self._memory = str(self.path) in (":memory:", "")
        self._lock = threading.RLock()
        self._shared: sqlite3.Connection | None = None
        if not self._memory:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._session() as conn:
            conn.executescript(_SCHEMA)

    # ── plumbing ──────────────────────────────────────────────────────────
    def _connect(self) -> sqlite3.Connection:
        if self._memory:
            # One connection for the object's whole life — see the module docstring.
            if self._shared is None:
                self._shared = sqlite3.connect(":memory:", timeout=10.0,
                                               check_same_thread=False)
                self._shared.row_factory = sqlite3.Row
            return self._shared
        conn = sqlite3.connect(str(self.path), timeout=10.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    @contextlib.contextmanager
    def _session(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = self._connect()
            try:
                yield conn
                conn.commit()
            finally:
                if not self._memory:
                    conn.close()

    def close(self) -> None:
        """Release the shared in-memory connection (tests and app shutdown)."""
        with self._lock:
            if self._shared is not None:
                try:
                    self._shared.close()
                except Exception:
                    pass
                self._shared = None

    def _insert(self, sql: str, params: tuple) -> int:
        with self._session() as conn:
            cur = conn.execute(sql, params)
            return int(cur.lastrowid or 0)

    # ── conversations ─────────────────────────────────────────────────────
    def add_turn(self, session: str, role: str, content: str, *,
                 provider: str = "", model: str = "") -> int:
        return self._insert(
            "INSERT INTO conversations (session, ts, role, content, provider, model)"
            " VALUES (?,?,?,?,?,?)",
            (str(session), _now(), str(role), redact(str(content)),
             str(provider), str(model)))

    def add_exchange(self, session: str, user: str, assistant: str, *,
                     provider: str = "", model: str = "") -> None:
        self.add_turn(session, "user", user)
        self.add_turn(session, "assistant", assistant, provider=provider, model=model)

    def history(self, session: str, limit: int = 24) -> list[dict[str, Any]]:
        """Oldest-first turns for the given session (the chat prompt shape)."""
        with self._session() as conn:
            rows = conn.execute(
                "SELECT role, content FROM conversations WHERE session = ?"
                " ORDER BY id DESC LIMIT ?", (str(session), int(limit))).fetchall()
        return [{"role": r["role"], "content": r["content"]} for r in reversed(rows)]

    def search_conversations(self, query: str, limit: int = 50) -> list[dict[str, Any]]:
        like = f"%{str(query).strip()}%"
        with self._session() as conn:
            rows = conn.execute(
                "SELECT id, ts, session, role, content FROM conversations"
                " WHERE content LIKE ? ORDER BY id DESC LIMIT ?",
                (like, int(limit))).fetchall()
        return [dict(r) for r in rows]

    # ── tool runs ─────────────────────────────────────────────────────────
    def record_tool_run(self, tool: str, args: dict[str, Any] | None = None, *,
                        ok: bool = True, level: int = 1, result: str = "",
                        error: str = "", ms: int = 0) -> int:
        return self._insert(
            "INSERT INTO tool_runs (ts, tool, args, ok, level, result, error, ms)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (_now(), str(tool), redact(_dumps(args or {})), 1 if ok else 0,
             int(level), redact(str(result))[:4000], redact(str(error))[:1000],
             int(ms)))

    def recent_tool_runs(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._session() as conn:
            rows = conn.execute(
                "SELECT id, ts, tool, ok, level, result, error, ms FROM tool_runs"
                " ORDER BY id DESC LIMIT ?", (int(limit),)).fetchall()
        return [dict(r) for r in rows]

    # ── agent runs ────────────────────────────────────────────────────────
    def record_agent_run(self, agent: str, task: str, *, ok: bool = True,
                         summary: str = "", ms: int = 0) -> int:
        return self._insert(
            "INSERT INTO agent_runs (ts, agent, task, ok, summary, ms)"
            " VALUES (?,?,?,?,?,?)",
            (_now(), str(agent), redact(str(task))[:2000], 1 if ok else 0,
             redact(str(summary))[:4000], int(ms)))

    def recent_agent_runs(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._session() as conn:
            rows = conn.execute(
                "SELECT id, ts, agent, task, ok, summary, ms FROM agent_runs"
                " ORDER BY id DESC LIMIT ?", (int(limit),)).fetchall()
        return [dict(r) for r in rows]

    # ── task records (automation, repair plans) ───────────────────────────
    def upsert_task(self, task_id: str | None, *, kind: str, title: str,
                    status: str = "pending", detail: str = "") -> str:
        tid = str(task_id or uuid.uuid4().hex[:12])
        now = _now()
        with self._session() as conn:
            exists = conn.execute("SELECT 1 FROM tasks WHERE id = ?", (tid,)).fetchone()
            if exists:
                conn.execute(
                    "UPDATE tasks SET status = ?, detail = ?, updated = ?,"
                    " title = ? WHERE id = ?",
                    (str(status), redact(str(detail))[:4000], now, str(title), tid))
            else:
                conn.execute(
                    "INSERT INTO tasks (id, ts, kind, title, status, detail, updated)"
                    " VALUES (?,?,?,?,?,?,?)",
                    (tid, now, str(kind), redact(str(title))[:300], str(status),
                     redact(str(detail))[:4000], now))
        return tid

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        with self._session() as conn:
            row = conn.execute("SELECT * FROM tasks WHERE id = ?",
                               (str(task_id),)).fetchone()
        return dict(row) if row else None

    def list_tasks(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._session() as conn:
            rows = conn.execute("SELECT * FROM tasks ORDER BY updated DESC LIMIT ?",
                                (int(limit),)).fetchall()
        return [dict(r) for r in rows]

    # ── facts ─────────────────────────────────────────────────────────────
    def remember(self, key: str, value: str, category: str = "notes",
                 source: str = "user") -> None:
        with self._session() as conn:
            conn.execute(
                "INSERT INTO facts (ts, category, key, value, source)"
                " VALUES (?,?,?,?,?)"
                " ON CONFLICT(category, key) DO UPDATE SET"
                " value = excluded.value, ts = excluded.ts, source = excluded.source",
                (_now(), str(category or "notes"), str(key), redact(str(value)),
                 str(source)))

    def recall(self, key: str, category: str | None = None) -> str | None:
        with self._session() as conn:
            if category:
                row = conn.execute(
                    "SELECT value FROM facts WHERE key = ? AND category = ?",
                    (str(key), str(category))).fetchone()
            else:
                row = conn.execute("SELECT value FROM facts WHERE key = ?"
                                   " ORDER BY ts DESC LIMIT 1", (str(key),)).fetchone()
        return row["value"] if row else None

    def search_facts(self, query: str = "", limit: int = 200) -> list[dict[str, Any]]:
        q = str(query or "").strip()
        with self._session() as conn:
            if q:
                like = f"%{q}%"
                rows = conn.execute(
                    "SELECT id, ts, category, key, value, source FROM facts"
                    " WHERE key LIKE ? OR value LIKE ? OR category LIKE ?"
                    " ORDER BY ts DESC LIMIT ?", (like, like, like, int(limit))).fetchall()
            else:
                rows = conn.execute(
                    "SELECT id, ts, category, key, value, source FROM facts"
                    " ORDER BY ts DESC LIMIT ?", (int(limit),)).fetchall()
        return [dict(r) for r in rows]

    def forget_fact(self, key: str, category: str | None = None) -> int:
        with self._session() as conn:
            if category:
                cur = conn.execute("DELETE FROM facts WHERE key = ? AND category = ?",
                                   (str(key), str(category)))
            else:
                cur = conn.execute("DELETE FROM facts WHERE key = ?", (str(key),))
            return int(cur.rowcount or 0)

    def facts_prompt_block(self, limit: int = 20) -> str:
        """A compact block for the chat system prompt. Empty when nothing is known."""
        rows = self.search_facts(limit=limit)
        if not rows:
            return ""
        lines = [f"- {r['key']}: {r['value']}" for r in rows]
        return "[WHAT YOU KNOW ABOUT THE USER]\n" + "\n".join(lines)

    # ── provider settings (never secrets) ────────────────────────────────
    def set_provider(self, role: str, provider: str, model: str = "",
                     privacy: str = "any") -> None:
        with self._session() as conn:
            conn.execute(
                "INSERT INTO provider_settings (role, provider, model, privacy, updated)"
                " VALUES (?,?,?,?,?)"
                " ON CONFLICT(role) DO UPDATE SET provider = excluded.provider,"
                " model = excluded.model, privacy = excluded.privacy,"
                " updated = excluded.updated",
                (str(role), str(provider), str(model), str(privacy), _now()))

    def get_providers(self) -> dict[str, dict[str, str]]:
        with self._session() as conn:
            rows = conn.execute("SELECT * FROM provider_settings").fetchall()
        return {r["role"]: {"provider": r["provider"], "model": r["model"],
                            "privacy": r["privacy"]} for r in rows}

    # ── activity events ───────────────────────────────────────────────────
    def log(self, kind: str, text: str, detail: str = "") -> None:
        self._insert("INSERT INTO events (ts, kind, text, detail) VALUES (?,?,?,?)",
                     (_now(), str(kind), redact(str(text))[:500],
                      redact(str(detail))[:2000]))

    def activity(self, limit: int = 100, kind: str = "") -> list[dict[str, Any]]:
        with self._session() as conn:
            if kind:
                rows = conn.execute(
                    "SELECT id, ts, kind, text, detail FROM events WHERE kind = ?"
                    " ORDER BY id DESC LIMIT ?", (str(kind), int(limit))).fetchall()
            else:
                rows = conn.execute(
                    "SELECT id, ts, kind, text, detail FROM events"
                    " ORDER BY id DESC LIMIT ?", (int(limit),)).fetchall()
        return [dict(r) for r in rows]

    # ── self-repair history ───────────────────────────────────────────────
    def record_repair_event(self, event: dict[str, Any]) -> None:
        """Persist sanitized diagnostics; do not store environment or file contents."""
        values = (
            str(event.get("error_id") or ""), float(event.get("ts") or _now()),
            redact(str(event.get("category") or "runtime"))[:80],
            redact(str(event.get("severity") or "medium"))[:20],
            redact(str(event.get("component") or "unknown"))[:160],
            redact(str(event.get("message") or ""))[:2000],
            redact(str(event.get("diagnostics") or ""))[:8000],
            redact(str(event.get("status") or "detected"))[:32],
        )
        if not values[0]:
            raise ValueError("repair event requires an error id")
        self._insert(
            "INSERT OR IGNORE INTO repair_history "
            "(error_id,ts,category,severity,component,message,diagnostics,status) "
            "VALUES (?,?,?,?,?,?,?,?)", values)

    def update_repair_event(self, error_id: str, **fields: Any) -> bool:
        allowed = {"status", "diagnosis", "repair_plan", "repair", "tests", "rollback"}
        updates = {key: value for key, value in fields.items() if key in allowed}
        if not updates:
            return False
        for key, value in list(updates.items()):
            if key == "tests":
                value = json.dumps(value, ensure_ascii=False, default=str)
            updates[key] = redact(str(value or ""))[:8000]
        assignments = ",".join(f"{key}=?" for key in updates)
        with self._session() as conn:
            cur = conn.execute(
                f"UPDATE repair_history SET {assignments} WHERE error_id=?",
                (*updates.values(), str(error_id)))
            return cur.rowcount > 0

    def repair_history(self, limit: int = 200, *, status: str = "",
                       severity: str = "") -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 1000))
        clauses, params = [], []
        if status:
            clauses.append("status=?"); params.append(str(status)[:32])
        if severity:
            clauses.append("severity=?"); params.append(str(severity)[:20])
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        with self._session() as conn:
            rows = conn.execute(
                "SELECT * FROM repair_history" + where + " ORDER BY ts DESC LIMIT ?",
                (*params, limit)).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            try:
                item["tests"] = json.loads(item.get("tests") or "[]")
            except (TypeError, json.JSONDecodeError):
                item["tests"] = []
            result.append(item)
        return result

    def delete_repair_history(self, error_id: str = "") -> int:
        with self._session() as conn:
            if error_id:
                cur = conn.execute("DELETE FROM repair_history WHERE error_id=?",
                                   (str(error_id),))
            else:
                cur = conn.execute("DELETE FROM repair_history")
            return int(cur.rowcount)

    def repair_counts(self) -> dict[str, int]:
        with self._session() as conn:
            rows = conn.execute(
                "SELECT status, COUNT(*) AS n FROM repair_history GROUP BY status"
            ).fetchall()
            total = conn.execute("SELECT COUNT(*) AS n FROM repair_history").fetchone()["n"]
            critical = conn.execute(
                "SELECT COUNT(*) AS n FROM repair_history WHERE severity='critical' "
                "AND status NOT IN ('verified','rejected','rolled_back','recovered')"
            ).fetchone()["n"]
        return {"total": int(total), "critical": int(critical),
                **{str(row["status"]): int(row["n"]) for row in rows}}

    # ── inspection & deletion (the Memory / History pages) ───────────────
    _DELETABLE = frozenset({"conversations", "tool_runs", "agent_runs", "tasks",
                            "facts", "events", "provider_settings"})

    def counts(self) -> dict[str, int]:
        out: dict[str, int] = {}
        with self._session() as conn:
            for table in sorted(self._DELETABLE):
                row = conn.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()
                out[table] = int(row["n"] if row else 0)
        return out

    def delete(self, table: str, record_id: Any) -> int:
        if table not in self._DELETABLE:
            raise ValueError(f"unknown table {table!r}")
        with self._session() as conn:
            cur = conn.execute(f"DELETE FROM {table} WHERE id = ?", (record_id,))
            return int(cur.rowcount or 0)

    def clear(self, table: str | None = None) -> int:
        """Delete everything from one table, or from every deletable table."""
        targets = [table] if table else sorted(self._DELETABLE)
        removed = 0
        with self._session() as conn:
            for target in targets:
                if target not in self._DELETABLE:
                    raise ValueError(f"unknown table {target!r}")
                removed += int(conn.execute(f"DELETE FROM {target}").rowcount or 0)
        return removed

    def stats(self) -> dict[str, Any]:
        try:
            size = self.path.stat().st_size if not self._memory else 0
        except OSError:
            size = 0
        return {"path": str(self.path), "bytes": size, "counts": self.counts()}
