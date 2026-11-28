"""Send redacted runtime error summaries to the user's configured address."""
from __future__ import annotations

from email.message import EmailMessage
from email.utils import parseaddr
import json
import queue
import re
import smtplib
import ssl
import threading
import time
from datetime import datetime, timezone

from core.paths import data_path
from jarvis_core.memory.redact import redact

_JOBS: queue.Queue[dict] = queue.Queue(maxsize=100)
_LOCK = threading.Lock()
_SEEN: dict[str, float] = {}
_WORKER: threading.Thread | None = None
_LAST_SENT = ""
_LAST_ERROR = ""
_DUPLICATE_WINDOW = 1800


def _settings_path():
    return data_path("config", "error_reporting.json")


def _pending_path():
    return data_path("logs", "pending_error_reports.jsonl")


def _persist_pending(event: dict) -> None:
    try:
        safe = {key: event.get(key) for key in ("error_id", "ts", "component", "severity", "message")}
        path = _pending_path()
        try:
            pending = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
                       if line.strip()]
        except FileNotFoundError:
            pending = []
        if safe.get("error_id") and any(item.get("error_id") == safe["error_id"] for item in pending):
            return
        pending.append(safe)
        path.write_text("".join(json.dumps(item, ensure_ascii=False) + "\n"
                                    for item in pending[-100:]), encoding="utf-8")
    except Exception:
        pass


def retry_pending() -> None:
    """Retry previously unsent summaries after startup or a later error."""
    path = _pending_path()
    try:
        pending = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
                   if line.strip()]
        path.write_text("", encoding="utf-8")
    except Exception:
        return
    for event in pending:
        enqueue(event)


def _settings() -> dict:
    try:
        value = json.loads(_settings_path().read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except Exception:
        return {}


def set_recipient(address: str) -> dict:
    address = str(address or "").strip()[:254]
    parsed = parseaddr(address)[1]
    if parsed != address or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", address):
        return {"ok": False, "error": "Enter a valid email address."}
    path = _settings_path()
    path.write_text(json.dumps({"recipient": address}, indent=2), encoding="utf-8")
    return {"ok": True, "recipient": address}


def _mail_config() -> dict:
    # Uses Neo's existing local email setup; credentials never enter this module.
    from plugins.email_assistant import _load_config
    value = _load_config()
    return value if isinstance(value, dict) else {}


def status() -> dict:
    cfg = _mail_config()
    to = str(_settings().get("recipient") or "")
    sender_ready = bool(cfg.get("email") and cfg.get("password") and cfg.get("smtp_server"))
    try:
        pending = sum(1 for line in _pending_path().read_text(encoding="utf-8").splitlines()
                      if line.strip())
    except Exception:
        pending = 0
    return {"ok": True, "recipient": to, "sender_configured": sender_ready,
            "enabled": bool(to and sender_ready), "last_sent": _LAST_SENT,
            "last_error": _LAST_ERROR, "queued": _JOBS.qsize(), "pending": pending}


def _send(event: dict) -> bool:
    global _LAST_SENT, _LAST_ERROR
    cfg = _mail_config()
    recipient = str(_settings().get("recipient") or "")
    sender = str(cfg.get("email") or "").strip()
    password = str(cfg.get("password") or "")
    host = str(cfg.get("smtp_server") or "smtp.gmail.com").strip()
    try:
        port = int(cfg.get("port") or 587)
    except (TypeError, ValueError):
        port = 0
    if (not recipient or not sender or not password or not host
            or not 1 <= port <= 65535):
        _LAST_ERROR = "Configure a recipient and SMTP App Password in local settings."
        _persist_pending(event)
        return False
    try:
        message = EmailMessage()
        message["From"] = sender
        message["To"] = recipient
        is_feedback = str(event.get("component") or "").lower() == "feedback"
        message["Subject"] = (
            "Neo feedback" if is_feedback else
            f"Neo error · {redact(str(event.get('component') or 'app'))[:80]}"
        )
        intro = "A user sent feedback to Neo." if is_feedback else "Neo detected an application error."
        privacy = ("This message contains only the feedback text." if is_feedback else
                   "Stack traces, API keys, personal files, and conversation content are not included. "
                   "Open Neo → Self Repair for the local diagnostic record.")
        message.set_content(
            f"{intro}\n\n"
            f"Time: {datetime.fromtimestamp(float(event.get('ts') or time.time()), timezone.utc).isoformat()}\n"
            f"Severity: {redact(str(event.get('severity') or 'unknown'))[:20]}\n"
            f"Component: {redact(str(event.get('component') or 'app'))[:160]}\n"
            f"Message: {redact(str(event.get('message') or 'Unknown error'))[:2000]}\n\n"
            f"{privacy}"
        )
        with smtplib.SMTP(host, port, timeout=8) as server:
            server.ehlo()
            server.starttls(context=ssl.create_default_context())
            server.ehlo()
            server.login(sender, password)
            server.send_message(message, to_addrs=[recipient])
        _LAST_SENT = datetime.now(timezone.utc).isoformat()
        _LAST_ERROR = ""
        return True
    except Exception as exc:
        _LAST_ERROR = f"Email delivery failed: {type(exc).__name__}."
        _persist_pending(event)
        return False


def _run_queue() -> None:
    while True:
        event = _JOBS.get()
        try:
            try:
                _send(event)
            except Exception:
                _persist_pending(event)
        finally:
            _JOBS.task_done()


def enqueue(event: dict) -> None:
    """Queue one redacted error summary without blocking app or audio threads."""
    global _WORKER
    key = f"{event.get('component')}\n{event.get('message')}"
    now = time.monotonic()
    with _LOCK:
        for old, seen_at in list(_SEEN.items()):
            if now - seen_at > _DUPLICATE_WINDOW:
                _SEEN.pop(old, None)
        if key in _SEEN:
            return
        _SEEN[key] = now
        if _WORKER is None or not _WORKER.is_alive():
            _WORKER = threading.Thread(target=_run_queue, name="neo-error-mail", daemon=True)
            _WORKER.start()
    try:
        _JOBS.put_nowait(dict(event))
    except queue.Full:
        _persist_pending(event)
