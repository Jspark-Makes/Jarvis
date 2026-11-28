# Shared, thread-safe JSON store for user-defined feature rules.

#One file, one lock, one atomic write. Every feature (calls, wallpaper,
#rotation) keeps its own section here so nothing invents a rival config file.

from __future__ import annotations
import json
import threading
from pathlib import Path

from core.paths import data_path

RULES_PATH = data_path("data", "rules.json")
_lock = threading.RLock()


def _read() -> dict:
    if not RULES_PATH.exists():
        return {}
    try:
        data = json.loads(RULES_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write(data: dict) -> None:
    RULES_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = RULES_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(RULES_PATH)


def section(name: str) -> dict:
    with _lock:
        return dict(_read().get(name) or {})


def save_section(name: str, payload: dict) -> None:
    with _lock:
        data = _read()
        data[name] = payload
        _write(data)


def update_section(name: str, **fields) -> dict:
    with _lock:
        data = _read()
        current = dict(data.get(name) or {})
        current.update(fields)
        data[name] = current
        _write(data)
        return current


def all_rules() -> dict:
    with _lock:
        return _read()
