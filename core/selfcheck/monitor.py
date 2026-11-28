"""Central, secret-redacting error capture for JARVIS runtime failures.

Capture is passive: this module records problems but never diagnoses or repairs
them from a logging callback. Analysis and remediation are explicit dashboard
actions, so provider outages cannot create repair loops or stall the UI.
"""
from __future__ import annotations

import asyncio
import logging
import os
import sys
import threading
import time
import traceback
import uuid
from typing import Callable

try:
    from jarvis_core.memory.redact import redact
except Exception:  # keep startup monitoring usable if the optional core is broken
    redact = lambda value: str(value)  # noqa: E731

from core.selfcheck import history

_lock = threading.RLock()
_listeners: list[Callable[[dict], None]] = []
_installed = False
_previous_sys_hook = None
_previous_thread_hook = None
_local = threading.local()
_handler: logging.Handler | None = None


def _category(component: str, message: str) -> str:
    text = f"{component} {message}".lower()
    for terms, name in (
        (("gemini", "ollama", "provider", "modelrouter"), "ai_provider"),
        (("vynex", "websocket", "socket", "integration"), "integration"),
        (("sqlite", "database", "db error", "operationalerror"), "database"),
        (("importerror", "modulenotfound", "dependency", "missing module"), "dependency"),
        (("agent", "task", "executor", "worker"), "agent"),
        (("qt", "qml", "webengine", "render", "nexus"), "ui"),
        (("config", "jsondecode", ".env"), "configuration"),
        (("memory", "resource", "memoryerror", "out of memory"), "resource"),
        (("startup", "main", "boot"), "startup"),
    ):
        if any(term in text for term in terms):
            return name
    return "runtime"


def _severity(level: int | str) -> str:
    if isinstance(level, str):
        value = level.lower()
        return value if value in {"critical", "high", "medium", "low"} else "medium"
    if level >= logging.CRITICAL:
        return "critical"
    if level >= logging.ERROR:
        return "high"
    if level >= logging.WARNING:
        return "medium"
    return "low"


def add_listener(callback: Callable[[dict], None]) -> None:
    with _lock:
        if callback not in _listeners:
            _listeners.append(callback)


def remove_listener(callback: Callable[[dict], None]) -> None:
    with _lock:
        if callback in _listeners:
            _listeners.remove(callback)


def record_error(message: str, *, component: str = "runtime",
                 category: str = "", severity: str = "high",
                 diagnostics: str = "", status: str = "detected") -> dict:
    """Create a unique sanitized event. Raw exception objects never enter SQLite."""
    safe_message = redact(str(message or "Unknown error"))[:2000]
    safe_diagnostics = redact(str(diagnostics or ""))[:8000]
    event = {
        "error_id": uuid.uuid4().hex,
        "ts": time.time(),
        "category": category or _category(component, safe_message),
        "severity": _severity(severity),
        "component": redact(str(component or "unknown"))[:160],
        "message": safe_message,
        "diagnostics": safe_diagnostics,
        "status": status,
    }
    if getattr(_local, "recording", False):
        return event
    _local.recording = True
    try:
        history.record(event)
    except Exception:
        # Error reporting must never become a second application failure.
        pass
    finally:
        _local.recording = False
    with _lock:
        listeners = tuple(_listeners)
    for callback in listeners:
        try:
            callback(dict(event))
        except Exception:
            pass
    if _installed and not os.environ.get("NEO_DISABLE_ERROR_EMAIL"):
        try:
            from core.selfcheck.email_reporter import enqueue
            enqueue(event)
        except Exception:
            pass
    return event


def capture_exception(error: BaseException, *, component: str = "runtime",
                      message: str = "Unhandled exception",
                      severity: str = "high") -> dict:
    details = "".join(traceback.format_exception(type(error), error, error.__traceback__))
    return record_error(f"{message}: {type(error).__name__}: {error}",
                        component=component, severity=severity,
                        diagnostics=details)


class _ErrorHandler(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        if record.levelno < logging.ERROR or getattr(_local, "recording", False):
            return
        try:
            message = record.getMessage()
            diagnostic = ("".join(traceback.format_exception(*record.exc_info))
                          if record.exc_info else "")
            record_error(message, component=record.name,
                         severity=_severity(record.levelno), diagnostics=diagnostic)
        except Exception:
            self.handleError(record)


def _sys_hook(exc_type, exc, tb) -> None:
    if _previous_sys_hook:
        _previous_sys_hook(exc_type, exc, tb)
    try:
        details = "".join(traceback.format_exception(exc_type, exc, tb))
        record_error(f"Uncaught exception: {exc_type.__name__}: {exc}",
                     component="python", severity="critical", diagnostics=details)
    except Exception:
        pass


def _thread_hook(args) -> None:
    if _previous_thread_hook:
        _previous_thread_hook(args)
    try:
        capture_exception(args.exc_value, component=args.thread.name,
                          message="Unhandled background-thread exception",
                          severity="critical")
    except Exception:
        pass


def install() -> None:
    """Install once; safe to call more than once during startup."""
    global _installed, _handler, _previous_sys_hook, _previous_thread_hook
    with _lock:
        if _installed:
            return
        _handler = _ErrorHandler()
        _handler.setLevel(logging.ERROR)
        root = logging.getLogger()
        root.addHandler(_handler)
        # The application logger deliberately disables propagation.
        logging.getLogger("jarvis").addHandler(_handler)
        _previous_sys_hook = sys.excepthook
        sys.excepthook = _sys_hook
        if hasattr(threading, "excepthook"):
            _previous_thread_hook = threading.excepthook
            threading.excepthook = _thread_hook
        _installed = True
    try:
        from core.selfcheck.email_reporter import retry_pending
        retry_pending()
    except Exception:
        pass


def install_asyncio(loop: asyncio.AbstractEventLoop) -> None:
    previous = loop.get_exception_handler()

    def handler(current_loop, context):
        error = context.get("exception")
        message = str(context.get("message") or "Uncaught asyncio error")
        if error is not None:
            capture_exception(error, component="asyncio", message=message)
        else:
            record_error(message, component="asyncio", severity="high",
                         diagnostics=str(context.get("future") or context.get("task") or ""))
        if previous:
            previous(current_loop, context)
        else:
            current_loop.default_exception_handler(context)

    loop.set_exception_handler(handler)


def status() -> dict:
    return {"installed": _installed, "counts": history.counts()}
