"""Token and cost accounting that survives a restart.

WHY SQLITE AND NOT A JSON FILE

    The dashboard's "Model Manager" page has to answer "what did this cost this
    week" while other threads are writing. One writer + many readers is exactly
    SQLite's job. The database lives under `data/`, never under `config/`
    (backup tools copy config), and it stores **no prompt or answer text** —
    only sizes, provider, model and outcome. A usage log that quoted user
    prompts would quietly become a second memory of everything asked.

WHAT THE NUMBERS MEAN

    `prompt_tokens` / `completion_tokens` are what the provider reported. When a
    provider omits usage, they are 0 and `cost_usd` is 0 — the ledger never
    estimates silently, because an estimate that looks like a bill is worse than
    an empty row. Local models always cost 0 by definition, not by estimate.

    One row = one attempt, including failures. A failed attempt with 0 tokens
    next to a success is the honest picture of a router that fell back.
"""

from __future__ import annotations

import contextlib
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator, Optional

from core.paths import data_path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PATH = data_path("data", "intelligence_usage.db")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS attempts (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    ts                REAL    NOT NULL,
    provider          TEXT    NOT NULL,
    model             TEXT    NOT NULL,
    prompt_tokens     INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd          REAL    NOT NULL DEFAULT 0,
    latency_s         REAL    NOT NULL DEFAULT 0,
    ok                INTEGER NOT NULL DEFAULT 1,
    error             TEXT    NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS attempts_ts ON attempts(ts);
"""


def estimate_tokens(text: str) -> int:
    """A deliberately crude upper-ish estimate (4 characters per token).

    Used only to reject a request against `max_cost_usd` *before* spending it.
    The real counts come back from the provider and replace it in the ledger.
    """
    return max(0, (len(text) + 3) // 4)


@dataclass(frozen=True)
class Totals:
    calls: int = 0
    failures: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


class UsageLedger:
    """Append-only attempt log. Safe to open from several threads."""

    def __init__(self, path: Optional[str | Path] = None) -> None:
        self.path = Path(path) if path else DEFAULT_PATH
        if str(self.path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._session() as conn:
            conn.executescript(_SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), timeout=5.0)
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    @contextlib.contextmanager
    def _session(self) -> Iterator[sqlite3.Connection]:
        """One connection, committed and CLOSED.

        CPython's sqlite3 context manager commits but does not close; on Windows
        the open handle keeps the .db file locked, which is exactly what broke
        the test suite's temporary directories. Closing is not optional here.
        """
        conn = self._connect()
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def record(self, *, provider: str, model: str, prompt_tokens: int = 0,
               completion_tokens: int = 0, cost_usd: float = 0.0,
               latency_s: float = 0.0, ok: bool = True, error: str = "") -> None:
        try:
            with self._session() as conn:
                conn.execute(
                    "INSERT INTO attempts (ts, provider, model, prompt_tokens,"
                    " completion_tokens, cost_usd, latency_s, ok, error)"
                    " VALUES (?,?,?,?,?,?,?,?,?)",
                    (time.time(), provider, model, int(prompt_tokens),
                     int(completion_tokens), float(cost_usd), float(latency_s),
                     1 if ok else 0, str(error)[:300]),
                )
        except Exception:
            # Accounting must never break an answer the user already received.
            pass

    def recent(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._session() as conn:
            rows = conn.execute(
                "SELECT ts, provider, model, prompt_tokens, completion_tokens,"
                " cost_usd, latency_s, ok, error FROM attempts"
                " ORDER BY id DESC LIMIT ?", (int(limit),)).fetchall()
        keys = ("ts", "provider", "model", "prompt_tokens", "completion_tokens",
                "cost_usd", "latency_s", "ok", "error")
        return [dict(zip(keys, row)) for row in rows]

    def summary(self, days: int = 7) -> list[dict[str, Any]]:
        since = time.time() - max(1, int(days)) * 86400
        with self._session() as conn:
            rows = conn.execute(
                "SELECT provider, model, COUNT(*),"
                " SUM(CASE WHEN ok = 0 THEN 1 ELSE 0 END),"
                " SUM(prompt_tokens), SUM(completion_tokens), SUM(cost_usd)"
                " FROM attempts WHERE ts >= ?"
                " GROUP BY provider, model ORDER BY SUM(cost_usd) DESC, COUNT(*) DESC",
                (since,)).fetchall()
        return [{"provider": r[0], "model": r[1], "calls": r[2],
                 "failures": r[3] or 0, "prompt_tokens": r[4] or 0,
                 "completion_tokens": r[5] or 0, "cost_usd": round(r[6] or 0.0, 6)}
                for r in rows]

    def totals(self, days: int = 7) -> Totals:
        since = time.time() - max(1, int(days)) * 86400
        with self._session() as conn:
            row = conn.execute(
                "SELECT COUNT(*), SUM(CASE WHEN ok = 0 THEN 1 ELSE 0 END),"
                " SUM(prompt_tokens), SUM(completion_tokens), SUM(cost_usd)"
                " FROM attempts WHERE ts >= ?", (since,)).fetchone()
        return Totals(calls=row[0] or 0, failures=row[1] or 0,
                      prompt_tokens=row[2] or 0, completion_tokens=row[3] or 0,
                      cost_usd=round(row[4] or 0.0, 6))

    def clear(self) -> None:
        """The user's deletion path for this store (settings page)."""
        with self._session() as conn:
            conn.execute("DELETE FROM attempts")
