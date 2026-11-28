"""Log-line classification shared by the HUD and its tests.

WHY THIS IS ITS OWN MODULE
    `_classify_log_entry` is pure string handling - no Qt, no I/O - but it lived
    inside `ui.py`, a 2,300-line PyQt6 module. Importing it therefore pulled in
    the whole Qt HUD, which made two things impossible:

      * testing the classifier without constructing a GUI;
      * running it in a process that already has a PySide6 QApplication, because
        PyQt6 and PySide6 cannot both load their Qt DLLs in one interpreter
        (the test suite hit exactly this and reported 9 spurious errors).

    Keeping the function here removes that coupling. `ui.py` re-exports it, so
    existing callers and `from ui import _classify_log_entry` keep working.
"""
from __future__ import annotations


def classify_log_entry(text: str, assistant_name: str = "JARVIS") -> tuple[str, str, str]:
    """Normalize conversation transcripts and system output for the HUD.

    Returns ``(tag, css_class, message)``.
    """
    raw = str(text or "")
    prefix, separator, message = raw.partition(":")
    normalized = prefix.strip().casefold()
    if separator and normalized in {"you", "user"}:
        return "USER", "user", message.strip()
    if separator and normalized in {"jarvis", "ai"}:
        return "JARVIS", "ai", message.strip()
    if separator and normalized == "chat_sent":
        return "JARVIS", "ai", message.strip()
    configured_name = str(assistant_name or "").strip()
    if (
        separator
        and configured_name
        and normalized == configured_name.casefold()
    ):
        return configured_name.upper(), "ai", message.strip()
    if raw.startswith("SYS:"):
        return "SYS", "", raw[4:].strip()
    if raw.startswith("ERR:"):
        return "ERR", "err", raw[4:].strip()
    if raw.startswith(("WHATSAPP:", "CALL")):
        return "WHATSAPP", "notif", raw
    if raw.startswith(("TASK:", "NOTE:", "CALENDAR:")):
        tag = raw.split(":", 1)[0]
        return tag, "ai", raw.split(":", 1)[1].strip()
    return "SYS", "", raw
