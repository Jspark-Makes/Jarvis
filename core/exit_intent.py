"""Small, explicit phrase matcher for direct assistant-close requests."""

from __future__ import annotations

import re

_GOODBYE = re.compile(
    r"^(?:(?:hey\s+)?(?:neo|jarvis)[\s,:-]+)?"
    r"(?:goodbye|good-bye|bye(?:\s+(?:now|for now))?|good\s*night|"
    r"see you(?:\s+later)?|that's all|that is all|"
    r"i(?:'m| am) leaving|i have to go|"
    r"close\s+(?:neo|jarvis)|shut down\s+(?:neo|jarvis)|exit\s+(?:neo|jarvis))"
    r"(?:[\s,:-]+(?:neo|jarvis))?[.!?]*$",
    re.IGNORECASE,
)


def is_goodbye_request(text: str) -> bool:
    """Match standalone goodbye/close commands without catching casual mentions."""
    normalized = re.sub(r"\s+", " ", str(text or "")).strip()
    return bool(normalized and _GOODBYE.fullmatch(normalized))
