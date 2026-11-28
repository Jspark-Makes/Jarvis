"""The JARVIS core: brain, intents, decisions, tools registry, recovery.

    from jarvis_core.core import Brain
    turn = Brain().ask("how much RAM am I using?")
    print(turn.reply)        # answered by a local tool, no network involved

Nothing here imports Qt. The Qt interface imports this package, not the other
way round (enforced by tests/test_jarvis_core_architecture.py).
"""

from jarvis_core.core.brain import Brain, Turn
from jarvis_core.core.decision import Decision, Verdict, decide, decide_clarify, decide_refuse, routing_for
from jarvis_core.core.recovery import Failure, attempt, classify, fallback_advice
from jarvis_core.core.registry import ToolRegistry, ToolResult, ToolSpec

__all__ = [
    "Brain", "Decision", "Failure", "ToolRegistry", "ToolResult", "ToolSpec", "Turn",
    "Verdict", "attempt", "classify", "decide", "decide_clarify", "decide_refuse",
    "fallback_advice", "routing_for",
]
