"""
core/tool_cache.py — structured tool-result cache (#18).

WHY
    Asking the same question twice in one conversation hit the network twice.
    "What's the weather?" → speak → "what's the weather?" again (a misheard word,
    a re-ask) → a second API call for an answer that cannot have changed in the
    eight seconds between them. Same for a repeated web search, a stock quote, a
    system-status read.

    Caching is the cheap, obvious win: the second answer is instant and costs
    nothing. What makes it safe rather than dangerous is that the TTL is *per
    tool*, chosen to match how fast each tool's answer actually goes stale.

DESIGN
    Cache the RESULT STRING the tool already returns, keyed on
    (tool_name, frozenset(args)). Nothing about the action pipeline changes: the
    action runs as before, its return value is stored, and a later identical call
    returns the stored string instead.

    TTL is a property of the *tool*, not the caller:
      * weather          — minutes; a forecast does not move between breaths
      * web_search       — a few minutes; news can, so keep it tight
      * system_status    — seconds; CPU% is a snapshot, not a fact

    Only explicitly-listed tools are ever cached. Anything that changes the
    machine (files, messages, power) is never in the table, so the cache can
    never serve a stale side effect — it only ever short-circuits reads.

    TTL of 0 / tool not in the table → run normally. "Fresh" mode bypasses the
    cache read and overwrites the entry, for a forced refresh.
"""

from __future__ import annotations

import threading
import time
from typing import Any

# tool_name -> TTL in seconds. Absence means "never cache this tool".
# These are deliberately short: the value is in collapsing a repeat within the
# SAME conversation, not in being a durable store. A cache that outlives the
# moment it was useful is just a way to be confidently wrong.
_DEFAULT_TTLS: dict[str, float] = {
    "web_search":     300.0,   # 5 min — headlines move, but not twice a minute
    "weather_report": 600.0,   # 10 min — a forecast is stable for that long
    "system_status":  5.0,     # 5 s  — a snapshot stays valid for a glance
    "flight_finder":  180.0,   # 3 min — prices hold within a single inquiry
    "stock_tracker":  20.0,    # 20 s  — quotes tick, so keep it short
    "define_word":    86400.0, # 1 day — a definition does not go stale
    "unit_convert":   0.0,     # never needed, but listed so put() accepts it
    "network_check":  30.0,    # 30 s — link state, not a snapshot of a fact
    "battery_report": 30.0,    # 30 s — percent moves slowly but it does move
}

# Hard ceiling on entries. Small on purpose: this is a conversation-scoped
# convenience, and an unbounded dict keyed on arbitrary query strings is a leak
# that grows with every distinct question ever asked.
_MAX_ENTRIES = 128

# Tools whose results are never cached regardless of the table — anything with a
# side effect, or that must reflect the exact instant it was called.
_NEVER_CACHE = {
    "open_app", "file_controller", "file_processor", "send_message", "reminder",
    "computer_control", "computer_settings", "browser_control", "desktop_control",
    "code_helper", "dev_agent", "game_updater", "shutdown_jarvis", "manage_monitor",
    "save_memory", "recall_memory", "undo", "screen_process", "close_camera",
    "identify_component", "draw_schematic", "focus_timer",
}

_lock = threading.Lock()
# key -> (expires_at_monotonic, result_string, inserted_at)
_store: dict[tuple, tuple[float, str, float]] = {}

_stats = {"hits": 0, "misses": 0, "stores": 0, "evictions": 0}


def _key(tool_name: str, args: dict) -> tuple:
    """Stable key from a tool name and its args.

    frozenset of the arg items, not the dict, so {a,b} and {b,a} collide as they
    should. Values are stringified because a JSON tool arg can arrive as int,
    str or float for the same concept ('5' vs 5)."""
    items = tuple(sorted((str(k), str(v)) for k, v in (args or {}).items()))
    return (tool_name, items)


def ttl_for(tool_name: str) -> float:
    if tool_name in _NEVER_CACHE:
        return 0.0
    return _DEFAULT_TTLS.get(tool_name, 0.0)


def get(tool_name: str, args: dict) -> str | None:
    """Return a fresh cached result, or None on a miss/expiry."""
    ttl = ttl_for(tool_name)
    if ttl <= 0:
        return None
    k = _key(tool_name, args)
    now = time.monotonic()
    with _lock:
        entry = _store.get(k)
        if entry is None:
            _stats["misses"] += 1
            return None
        expires_at, result, _ins = entry
        if now >= expires_at:
            _store.pop(k, None)
            _stats["misses"] += 1
            return None
        _stats["hits"] += 1
        return result


def put(tool_name: str, args: dict, result: str) -> None:
    """Store a result for the tool's TTL. No-ops for uncached tools or empties."""
    ttl = ttl_for(tool_name)
    if ttl <= 0 or not result:
        return
    # Never cache a failure — a transient "Search failed" must not stick.
    if result.startswith(("Search failed", "No results", "Tool '", "Unknown tool")):
        return
    k = _key(tool_name, args)
    now = time.monotonic()
    with _lock:
        _store[k] = (now + ttl, str(result), now)
        _stats["stores"] += 1
        # Evict the closest-to-expiry entries when over budget.
        while len(_store) > _MAX_ENTRIES:
            oldest = min(_store, key=lambda kk: _store[kk][0])
            _store.pop(oldest, None)
            _stats["evictions"] += 1


def clear() -> None:
    with _lock:
        _store.clear()


def stats() -> dict:
    with _lock:
        return dict(_stats, size=len(_store))


def configure(ttls: dict[str, float] | None = None) -> None:
    """Override or extend the TTL table at runtime (from config)."""
    if not ttls:
        return
    for name, secs in ttls.items():
        try:
            _DEFAULT_TTLS[str(name)] = float(secs)
        except (TypeError, ValueError):
            continue
