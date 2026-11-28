"""Computer Use — Manus-style local agent control for JARVIS.

THE FOUR LAYERS, AND WHY EACH ONE IS SEPARATE

    sandbox     what the agent may touch: an explicit folder allowlist, a command
                risk classifier, and the two execution primitives (shell, Python).
    planner     one request -> an ordered, typed plan.
    executor    one step -> an observation. No decisions; it carries them out.
    critic      does the observation satisfy the step? Continue, repair, or stop.

    `agent.py` runs the loop over those four. `tools.py` is the model-facing
    surface. Keeping the sandbox free of any LLM call means the safety rules can
    be tested without a network, and means a hostile or confused model cannot
    argue its way past them — it can only get a refusal.

WHAT THIS IS NOT

    It is not a shell. The plan the model writes is DATA, and every command in it
    is classified and, unless the user has approved that exact command (or that
    shape of command) before, gated behind the same UI-issued confirmation the
    rest of JARVIS uses. The model never holds the confirmation token.
"""

from __future__ import annotations

from core.features.computer_use import sandbox  # noqa: F401

__all__ = ["sandbox"]
