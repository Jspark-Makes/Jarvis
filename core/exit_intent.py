"""Small, explicit phrase matcher for direct assistant-close requests."""

from __future__ import annotations

import re

_GOODBYE = re.compile(
    r"^(?:(?:hey\s+)?jarvis[\s,:-]+)?"
    r"(?:goodbye|good-bye|bye(?:\s+(?:now|for now))?|good night|"
    r"see you(?:\s+later)?|that's all|that is all|"
    r"i(?:'m| am) leaving|i have to go|"
    r"close jarvis|shut down jarvis|exit jarvis)"
    r"(?:[\s,:-]+jarvis)?[.!?]*$",
    re.IGNORECASE,
)


def is_goodbye_request(text: str) -> bool:
    """Match standalone goodbye/close commands without catching casual mentions."""
    normalized = re.sub(r"\s+", " ", str(text or "")).strip()
    return bool(normalized and _GOODBYE.fullmatch(normalized))
