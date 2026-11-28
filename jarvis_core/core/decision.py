"""Decision engine: for each step, what to do right now.

Given an intent or a plan step plus the current state, decide one of:

    RUN_NOW       Level 1 — no approval needed
    ASK_APPROVAL  Level 2/3 — mint a token, show the card, wait
    ANSWER        nothing to execute; answer from memory/tools knowledge
    CLARIFY       the request is ambiguous (which drive? which app?)
    REFUSE        impossible, forbidden, or unsafe — with a reason

This is deliberately a function, not a model call: a decision must be
reproducible and auditable. The model may PROPOSE a plan; it never decides on
its own whether a step may run.

The engine also owns the model-routing policy (spec §5): which privacy and
complexity a question implies. That mapping lives here so the brain and the
agents both route the same way.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Optional

from jarvis_core.safety import ActionLevel, level_of


class Decision(str, Enum):
    RUN_NOW = "run_now"
    ASK_APPROVAL = "ask_approval"
    ANSWER = "answer"
    CLARIFY = "clarify"
    REFUSE = "refuse"


@dataclass(frozen=True)
class Verdict:
    decision: Decision
    action: str = ""
    level: ActionLevel = ActionLevel.SAFE
    reason: str = ""
    question: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"decision": self.decision.value, "action": self.action,
                "level": int(self.level), "level_label": self.level.label,
                "reason": self.reason, "question": self.question}


def decide(tool: str, *, approval_token: str = "", args: Optional[dict[str, Any]] = None
           ) -> Verdict:
    """What to do with one tool action, from its declared level alone."""
    level = level_of(tool)
    if level == ActionLevel.SAFE:
        return Verdict(Decision.RUN_NOW, tool, level, "read-only")
    if approval_token:
        return Verdict(Decision.RUN_NOW, tool, level, "token supplied; the gate verifies it")
    return Verdict(Decision.ASK_APPROVAL, tool, level,
                   f"{level.label} action: {tool.replace('_', ' ')} needs your approval")


def decide_clarify(field: str, options: list[str] | None = None) -> Verdict:
    question = f"Which {field}?" if not options else \
        f"Which {field}? Options: {', '.join(options[:6])}"
    return Verdict(Decision.CLARIFY, reason=f"missing {field}", question=question)


def decide_refuse(reason: str, tool: str = "") -> Verdict:
    return Verdict(Decision.REFUSE, tool, level_of(tool) if tool else ActionLevel.SAFE,
                   reason)


# ── model routing policy ────────────────────────────────────────────────────
_PRIVATE_HINTS = ("my file", "my code", "private", "password", "salary", "medical",
                  "gizli", "özel", "şifre", "belgem")
_HARD_HINTS = ("debug", "why does", "refactor", "architect", "prove", "derive",
               "optimi", "explain in detail", "review my", "patch")


def routing_for(text: str, *, screen: bool = False) -> dict[str, Any]:
    """The routing request implied by a message.

    Privacy wins over complexity: a private question stays local even if it is
    hard, and if no local model can serve it the router says so instead of
    quietly shipping it to a cloud provider.
    """
    low = (text or "").lower()
    privacy = "prefer_local" if any(h in low for h in _PRIVATE_HINTS) else "any"
    complexity = "high" if any(h in low for h in _HARD_HINTS) or len(low) > 400 else "medium"
    if len(low) < 40 and screen is False:
        complexity = "low"
    needs = {"chat"}
    if screen:
        needs.add("vision")
    return {"privacy": privacy, "complexity": complexity, "needs": frozenset(needs)}
