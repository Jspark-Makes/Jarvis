"""Scrub credentials before anything is written to the memory database.

WHY THIS EXISTS
    The memory engine stores conversations verbatim, and people paste keys into
    chat. Storing `sk-...` in a plain SQLite file turns "a memory of what I
    asked" into "a copy of my credentials on disk". The rule from the spec is
    blunt: never store API keys or passwords in ordinary memory.

WHAT IT DOES NOT DO
    It is not a guarantee. A key with no recognisable shape passes through. The
    real control is that provider secrets live in `.env` and the memory engine
    is never handed one; this is the second line of defence.
"""

from __future__ import annotations

import re

_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # OpenAI / OpenRouter style
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}"), "[REDACTED_KEY]"),
    # Anthropic
    (re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{16,}"), "[REDACTED_KEY]"),
    # Google
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{30,}"), "[REDACTED_KEY]"),
    # GitHub
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"), "[REDACTED_KEY]"),
    # Slack
    (re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}"), "[REDACTED_KEY]"),
    # Any long bearer token
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-]{20,}"), "Bearer [REDACTED_KEY]"),
    # key=value / key: value / "key": "value" for credential-ish names
    (re.compile(
        r"(?i)\b(api[_-]?key|apikey|secret|password|passwd|pwd|token|"
        r"client[_-]?secret|access[_-]?key)\b(\s*[:=]\s*)([\"']?)([^\s\"',;}]{4,})"),
        r"\1\2\3[REDACTED]"),
)

MASK = "[REDACTED]"


def redact(text: str) -> str:
    """Return `text` with recognisable credentials replaced by markers."""
    if not text:
        return text
    out = str(text)
    for pattern, repl in _PATTERNS:
        out = pattern.sub(repl, out)
    return out


def contains_secret(text: str) -> bool:
    """True when redaction would change the text (used by tests and the UI)."""
    return bool(text) and redact(str(text)) != str(text)
