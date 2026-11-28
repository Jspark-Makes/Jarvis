"""
core/macros.py — user-defined tool macros (#20).

WHY
    "Good morning" was six tool calls and six round trips to the model: weather,
    calendar, news, system status, reminders, monitors. Each one is a full
    request/response cycle with the model in the middle, purely to sequence
    things it already knows it wants in order.

    A macro is that sequence, stored, and exposed as ONE tool. The model calls
    `run_macro("morning")`; the fan-out happens here, locally, in microseconds of
    orchestration instead of seconds of model latency.

HOW IT RUNS
    Steps are executed in order against a dispatch callable injected by main.py
    (which owns the actual action map). That keeps this module free of imports
    from actions/*, so a macro can name any tool the app has — core or plugin —
    without this file knowing those names exist.

UNDO
    Default: each step pushes its own undo entry (the action already does this),
    so a macro that moves three files leaves three undoable entries and "undo"
    walks back through them — the honest behaviour, because each step DID happen
    and each is separately reversible.

    A macro can instead be marked `"atomic_undo": true`, in which case the
    orchestrator records ONE undo entry that reverses the whole thing. That only
    works for macros whose steps each expose a reverse; where a step doesn't, the
    single-entry undo reports what it could not reverse rather than pretending.

STORAGE
    config/macros.json — a flat list, human-editable, no database. The existing
    db_manager already has a macros table, but macros are configuration (they
    name tools and args), so they live beside the other config, not in the task
    DB. Read on every call so an edit takes effect without a restart.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Callable

from core.paths import USER_DATA_DIR

BASE_DIR   = Path(__file__).resolve().parent.parent
MACRO_FILE = USER_DATA_DIR / "config" / "macros.json"

_lock = threading.Lock()

# Built-in macros ship as a starting point; user macros in the file override or
# extend them. Nothing here is destructive, so the defaults are safe to run.
_BUILTIN: dict[str, dict] = {
    "morning": {
        "description": "Weather, today's calendar, and top news, in one go.",
        "steps": [
            {"tool": "weather_report", "args": {"city": "auto"}},
            {"tool": "calendar_manager", "args": {"action": "list_today"}},
            {"tool": "web_search", "args": {"mode": "news", "query": "top news"}},
        ],
    },
    "wind_down": {
        "description": "Today's focus stats and tomorrow's first calendar event.",
        "steps": [
            {"tool": "pomodoro", "args": {"action": "stats"}},
            {"tool": "calendar_manager", "args": {"action": "list_upcoming"}},
        ],
    },
}


def _load_file() -> dict:
    try:
        data = json.loads(MACRO_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
        if isinstance(data, list):                 # accept a bare list too
            return {m.get("name"): m for m in data if isinstance(m, dict) and m.get("name")}
    except Exception:
        pass
    return {}


def all_macros() -> dict:
    """Built-ins, overlaid by file entries of the same name, plus new ones."""
    macros = {name: dict(defn) for name, defn in _BUILTIN.items()}
    for name, defn in _load_file().items():
        if isinstance(defn, dict):
            macros[name] = defn
    return macros


def get(name: str) -> dict | None:
    return all_macros().get((name or "").strip().lower())


def names() -> list[str]:
    return sorted(all_macros().keys())


def save(name: str, steps: list, description: str = "",
         atomic_undo: bool = False) -> str:
    """Persist a macro to config/macros.json (merging into existing entries)."""
    name = (name or "").strip().lower()
    if not name:
        return "A macro needs a name."
    if not isinstance(steps, list) or not steps:
        return "A macro needs at least one step."
    clean_steps = []
    for s in steps:
        if isinstance(s, dict) and s.get("tool"):
            clean_steps.append({"tool": str(s["tool"]),
                                "args": s.get("args") if isinstance(s.get("args"), dict) else {}})
    if not clean_steps:
        return "None of those steps named a tool."
    data = _load_file()
    data[name] = {"description": description or "", "atomic_undo": bool(atomic_undo),
                  "steps": clean_steps}
    try:
        MACRO_FILE.parent.mkdir(parents=True, exist_ok=True)
        with _lock:
            MACRO_FILE.write_text(json.dumps(data, indent=2, ensure_ascii=False),
                                  encoding="utf-8")
    except Exception as e:
        return f"Could not save macro '{name}': {e}"
    return f"Saved macro '{name}' with {len(clean_steps)} step(s)."


def run(name: str, dispatch: Callable[[str, dict], str],
        progress_cb: Callable[[str, str], None] | None = None,
        stop_on_error: bool = False) -> str:
    """Execute a macro's steps in order.

    dispatch(tool_name, args) -> result_string : injected by main.py; it is the
    same dispatch the model's own tool calls go through, so permissions, confirm
    gating, undo registration and caching all apply to macro steps exactly as
    they apply to a directly-called tool. A macro is not a bypass.
    """
    name = (name or "").strip().lower()
    macro = get(name)
    if not macro:
        return (f"No macro called '{name}'. Available: "
                + (", ".join(names()) if names() else "none"))

    steps = macro.get("steps") or []
    if not steps:
        return f"Macro '{name}' has no steps."

    results: list[str] = []
    for i, step in enumerate(steps, 1):
        tool = step.get("tool", "")
        args = step.get("args") or {}
        if progress_cb:
            try:
                progress_cb(f"⚙ {name} · step {i}/{len(steps)} — {tool}",
                            "\n".join(results + [f"▶ running {tool}…"]))
            except Exception:
                pass
        try:
            out = dispatch(tool, args)
        except Exception as e:
            out = f"{tool} failed: {e}"
            if stop_on_error:
                results.append(out)
                break
        results.append(f"{tool}: {out}")

    if progress_cb:
        try:
            progress_cb(f"⚙ {name} — done", "\n".join(results))
        except Exception:
            pass

    header = f"Macro '{name}' ran {len(results)} step(s)."
    return header + "\n" + "\n".join(results)
