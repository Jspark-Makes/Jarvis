"""Structured local logging and lightweight runtime metrics for JARVIS."""
from __future__ import annotations

import json
import logging
import threading
import time
from collections import Counter
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from core.paths import data_path

_LOCK = threading.Lock()
_COUNTS: Counter[str] = Counter()
_START = time.time()
_CONFIGURED = False

# Lazy log path – evaluates at configure() time so JARVIS_USER_DATA_DIR works
def _log_path() -> Path:
    return data_path("logs", "jarvis.jsonl")


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        message = record.getMessage()
        exception = self.formatException(record.exc_info) if record.exc_info else ""
        try:
            from jarvis_core.memory.redact import redact
            message = redact(message)
            exception = redact(exception)
        except Exception:
            pass
        payload = {
            "time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(record.created)),
            "level": record.levelname,
            "logger": record.name,
            "message": message,
        }
        if exception:
            payload["exception"] = exception
        return json.dumps(payload, ensure_ascii=True)


def configure() -> logging.Logger:
    """Install one rotating JSON-lines handler and return the app logger."""
    global _CONFIGURED
    logger = logging.getLogger("jarvis")
    with _LOCK:
        if _CONFIGURED:
            return logger
        _log_path().parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            _log_path(), maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
        )
        handler.setFormatter(_JsonFormatter())
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False
        _CONFIGURED = True
    return logger


def event(name: str, **fields: Any) -> None:
    """Record a structured event and increment its in-memory counter."""
    key = str(name or "event")
    with _LOCK:
        _COUNTS[key] += 1
    logger = configure()
    logger.info("%s %s", key, json.dumps(fields, ensure_ascii=True, sort_keys=True))


def exception(message: str, error: BaseException) -> None:
    logger = configure()
    logger.exception("%s: %s", message, error)


def snapshot() -> dict[str, Any]:
    """Return process metrics suitable for the HUD or diagnostics endpoint."""
    with _LOCK:
        counts = dict(_COUNTS)
    return {
        "uptime_seconds": round(max(0.0, time.time() - _START), 3),
        "events": counts,
        "log_file": str(_log_path()),
    }
