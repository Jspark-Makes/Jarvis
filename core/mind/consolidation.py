# Multi-day journal consolidation: raw journal -> daily summaries -> durable memory.



















from __future__ import annotations
import json
import re
import threading
import time
from collections import Counter
from dataclasses import dataclass, field, asdict
from datetime import datetime, timedelta
from pathlib import Path

from core.mind import journal

from core.paths import USER_DATA_DIR

BASE_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = USER_DATA_DIR / "data" / "mind"
DAILY_PATH = DATA_DIR / "daily_summaries.json"
DURABLE_PATH = DATA_DIR / "durable_memory.json"

_lock = threading.RLock()

# A theme must show up on this many distinct days before it is promoted.
PROMOTION_THRESHOLD = 3
# A durable fact with no reinforcement for this long is demoted, not deleted.
DECAY_DAYS = 45
DAILY_RETENTION_DAYS = 30

# Words that appear in every observation and therefore carry no signal.
_STOPWORDS = {
    "hour", "tasks", "blocked", "app", "unknown", "the", "and", "with", "for",
    "from", "that", "this", "was", "were", "are", "has", "had", "not", "but",
    "its", "it's", "run", "ran", "tick", "mind", "online", "offline", "action",
    "decide", "observe", "plan", "act", "reflect",
}


@dataclass
class DailySummary:
    date: str
    entries: int = 0
    themes: list = field(default_factory=list)
    summary: str = ""
    created_at: float = 0.0


@dataclass
class DurableFact:
    text: str
    days_seen: list = field(default_factory=list)   # ISO dates
    first_seen: float = 0.0
    last_seen: float = 0.0
    reinforcements: int = 0
    active: bool = True


# ── storage ─────────────────

def _read(path: Path, default):
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _write(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def load_daily() -> dict:
    with _lock:
        data = _read(DAILY_PATH, {})
        return data if isinstance(data, dict) else {}


def load_durable() -> dict:
    with _lock:
        data = _read(DURABLE_PATH, {})
        return data if isinstance(data, dict) else {}


def _save_daily(data: dict) -> None:
    with _lock:
        _write(DAILY_PATH, data)


def _save_durable(data: dict) -> None:
    with _lock:
        _write(DURABLE_PATH, data)


# ── theme extraction (works with no model) ──

def extract_themes(entries: list) -> list[str]:
    """"""
    words: Counter = Counter()
    for entry in entries:
        text = str(getattr(entry, "content", "")).lower()
        for token in re.split(r"[^a-z0-9_]+", text):
            if len(token) > 3 and token not in _STOPWORDS and not token.isdigit():
                words[token] += 1
    return [word for word, count in words.most_common(8) if count >= 2]


# ── summarisation (uses the local model when it is up) ──

_SUMMARY_SYSTEM = (
    "You compress a day of an AI assistant's internal log into at most two "
    "sentences. Report only what actually happened or what recurs. Never invent "
    "events, never speculate, and never mention the log format itself."
)


def summarise_day(date_label: str, themes: list, count: int) -> str:
    from core.mind import prompt as mind_prompt
    if not themes:
        return f"{count} observations on {date_label}; no recurring theme."
    joined = ", ".join(themes)
    text = mind_prompt.ask(
        _SUMMARY_SYSTEM,
        f"Date: {date_label}\nObservations: {count}\nRecurring themes: {joined}",
        timeout=60,
    )
    if text:
        return text.strip()[:400]
    # Offline fallback: a plain, honest label rather than a fabricated sentence.
    return f"{count} observations on {date_label}; recurring: {joined}."


# ── the consolidation pass ──

def consolidate(now: float | None = None, force: bool = True) -> dict:
    """Compress journal entries older than today into a daily summary.

    Safe to run repeatedly: a day already summarised is skipped unless it grew.
    Returns a small report so the caller can log what happened.
    """
    now = now or time.time()
    today = datetime.fromtimestamp(now).strftime("%Y-%m-%d")
    cutoff = now - 86400

    entries = [t for t in journal.tail(5000) if t.ts < cutoff]
    if not entries:
        return {"summarised": 0, "promoted": 0, "decayed": 0, "reason": "nothing older than 24h"}

    # Group by the local date the entry was written.
    by_day: dict[str, list] = {}
    for entry in entries:
        day = datetime.fromtimestamp(entry.ts).strftime("%Y-%m-%d")
        by_day.setdefault(day, []).append(entry)

    daily = load_daily()
    summarised = 0
    for day, day_entries in by_day.items():
        existing = daily.get(day) or {}
        if existing.get("entries") == len(day_entries) and existing.get("summary"):
            continue                                   # already current
        themes = extract_themes(day_entries)
        daily[day] = asdict(DailySummary(
            date=day,
            entries=len(day_entries),
            themes=themes,
            summary=summarise_day(day, themes, len(day_entries)),
            created_at=now,
        ))
        summarised += 1

    # Retention: drop daily rows past the window so the file cannot grow forever.
    oldest = (datetime.fromtimestamp(now) - timedelta(days=DAILY_RETENTION_DAYS)).strftime("%Y-%m-%d")
    daily = {day: row for day, row in daily.items() if day >= oldest}
    _save_daily(daily)

    promoted, decayed = _promote_and_decay(daily, now)
    return {"summarised": summarised, "promoted": promoted, "decayed": decayed,
            "days_known": len(daily)}


def _theme_days(daily: dict) -> dict[str, set]:
    "theme -> set of dates it appeared on."
    index: dict[str, set] = {}
    for day, row in daily.items():
        for theme in (row.get("themes") or []):
            index.setdefault(theme, set()).add(day)
    return index


def _promote_and_decay(daily: dict, now: float) -> tuple[int, int]:
    """Promote themes seen on enough distinct days; decay stale durable facts.

    The distinct-day requirement is the whole point: it filters out a single
    noisy session, which is exactly the failure mode a naive frequency count has.
    """
    durable = load_durable()
    index = _theme_days(daily)
    promoted = 0

    for theme, days in index.items():
        if len(days) < PROMOTION_THRESHOLD:
            continue
        key = theme.lower()
        fact = durable.get(key)
        if fact is None:
            durable[key] = asdict(DurableFact(
                text=f"Recurring theme in JARVIS's own activity: {theme}",
                days_seen=sorted(days),
                first_seen=now,
                last_seen=now,
                reinforcements=len(days),
            ))
            promoted += 1
        else:
            merged = sorted(set(fact.get("days_seen") or []) | set(days))
            fact["days_seen"] = merged
            fact["reinforcements"] = len(merged)
            fact["last_seen"] = now
            fact["active"] = True

    decayed = 0
    horizon = now - DECAY_DAYS * 86400
    for fact in durable.values():
        if fact.get("active") and fact.get("last_seen", 0) < horizon:
            fact["active"] = False          # demoted, never deleted
            decayed += 1

    _save_durable(durable)
    return promoted, decayed


def due_for_run(now: float | None = None, hour: int = 3) -> bool:
    "True when the nightly window has passed and today has not run yet."
    now = now or time.time()
    stamp = datetime.fromtimestamp(now)
    if stamp.hour < hour:
        return False
    daily = load_daily()
    today = stamp.strftime("%Y-%m-%d")
    return daily.get(today, {}).get("created_at", 0) < now - 3600 or today not in daily


# ── read models for the HUD ─────────────────

def timeline(limit_days: int = 14) -> dict:
    daily = load_daily()
    durable = load_durable()
    today = datetime.now().strftime("%Y-%m-%d")

    today_rows = [row for day, row in daily.items() if day == today]
    week_cut = (datetime.now() - timedelta(days=7)).strftime("%Y-%m-%d")
    week_rows = [(day, row) for day, row in daily.items() if week_cut <= day < today]

    return {
        "today": {
            "entries": sum(r.get("entries", 0) for r in today_rows),
            "themes": [t for r in today_rows for t in (r.get("themes") or [])][:6],
        },
        "this_week": [
            {"date": day, "entries": row.get("entries", 0),
             "summary": row.get("summary", "")}
            for day, row in sorted(week_rows, reverse=True)
        ],
        "long_term": [
            {"text": f.get("text", ""), "days": len(f.get("days_seen") or []),
             "active": bool(f.get("active", True))}
            for f in sorted(durable.values(), key=lambda x: -x.get("reinforcements", 0))
            if f.get("active", True)
        ][:12],
        "counts": {"days_known": len(daily), "durable": len(durable)},
    }


def search_daily(query: str, limit: int = 10) -> list[dict]:
    "Answer 'what did I work on last Tuesday' style questions."
    if not query:
        return []
    needle = query.lower().strip()
    hits = []
    for day, row in sorted(load_daily().items(), reverse=True):
        haystack = f"{row.get('summary', '')} {' '.join(row.get('themes') or [])}".lower()
        if needle in haystack or needle in day:
            hits.append({"date": day, "summary": row.get("summary", ""),
                         "themes": row.get("themes") or []})
        if len(hits) >= limit:
            break
    return hits
