"""Recovery engine: what to do when a step fails.

JARVIS keeps control of error handling (spec §4). That means every failure is
CLASSIFIED, not just reported, and the classification decides the response:

    retryable   transient (timeout, rate limit, connection reset) -> retry once,
                with a short backoff, then treat as permanent.
    approval    the safety gate refused for want of a token -> ask the user.
    permanent   bad arguments, missing dependency, unsupported OS -> report the
                real cause and stop; never pretend it worked.
    provider    a model failed -> the router already moved to the next
                candidate; if all failed, degrade to offline tools.

The engine also owns the crash guard: any exception inside a step is captured
into a `Failure` with enough context to show the user, and the brain keeps
answering. One broken tool must never take the assistant down.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

RECOVERY = {
    "transient": "retry",
    "approval": "ask",
    "permanent": "stop",
    "provider": "fallback",
}

_TRANSIENT = re.compile(
    r"(timeout|timed out|temporar|rate limit|429|too many requests|connection reset|"
    r"connection aborted|network is unreachable|resource temporarily unavailable|"
    r"503|502|504|try again)", re.IGNORECASE)
_APPROVAL = re.compile(r"(approval|permission|requires? (admin|administrator)|access is denied|"
                       r"access denied)", re.IGNORECASE)


@dataclass
class Failure:
    tool: str
    message: str
    kind: str                       # transient | approval | permanent | provider
    attempts: int = 1
    recovered: bool = False

    @property
    def action(self) -> str:
        return RECOVERY.get(self.kind, "stop")

    def to_dict(self) -> dict[str, Any]:
        return {"tool": self.tool, "message": self.message, "kind": self.kind,
                "action": self.action, "attempts": self.attempts,
                "recovered": self.recovered}


def classify(message: str, *, needs_approval: bool = False) -> str:
    if needs_approval:
        return "approval"
    text = str(message or "")
    if _TRANSIENT.search(text):
        return "transient"
    if _APPROVAL.search(text):
        return "approval"
    return "permanent"


def attempt(fn: Callable[[], Any], *, tool: str = "step", retries: int = 1,
            backoff: float = 0.75) -> tuple[Any, Optional[Failure]]:
    """Run `fn`, retrying once on a transient failure. Returns (value, failure).

    A permanent failure is returned immediately — retrying "file not found"
    three times does not make it found, it only delays the truth.
    """
    last: Optional[Failure] = None
    for try_index in range(max(1, retries + 1)):
        try:
            return fn(), None
        except Exception as exc:
            kind = classify(f"{type(exc).__name__}: {exc}")
            last = Failure(tool, f"{type(exc).__name__}: {exc}", kind,
                           attempts=try_index + 1)
            if kind != "transient" or try_index >= retries:
                return None, last
            time.sleep(backoff * (try_index + 1))
    return None, last


def fallback_advice(failure: Failure) -> str:
    """One honest sentence for the user, tailored to the failure kind."""
    if failure.kind == "approval":
        return ("That needs your approval. Use the confirmation card to allow it, "
                "or tell me to cancel.")
    if failure.kind == "transient":
        return ("A temporary problem stopped that (network or service busy). "
                "I tried again; it still failed. Want me to retry later?")
    if failure.kind == "provider":
        return ("No AI provider could answer that. Local tools still work — ask me "
                "for system status, disk, cleanup, startup or security offline.")
    return f"That failed: {failure.message}"


def from_result(result: Any) -> Optional[Failure]:
    """Build a Failure from a ToolResult-like object that did not succeed."""
    ok = getattr(result, "ok", True)
    if ok:
        return None
    needs = bool(getattr(result, "needs_approval", False))
    error = str(getattr(result, "error", "") or "unknown error")
    return Failure(tool=str(getattr(result, "tool", "tool")), message=error,
                   kind=classify(error, needs_approval=needs))
