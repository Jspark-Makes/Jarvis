# PILLAR 3 (reasoning) - turn world state into a single candidate action.




from __future__ import annotations
import json
from dataclasses import dataclass, field
from core.mind import journal
from core.mind import prompt as mind_prompt
from core.mind import self_model
from core.mind import self_preserve
from core.mind.beliefs import beliefs
from core.mind.catalog import available_actions
from core.mind.goals import active as active_goals

SYSTEM = """You are JARVIS deciding what, if anything, to do next on your own.

You observe the world, weigh your own goals, and propose AT MOST ONE action.
You never send messages, never place calls, never delete files and never run
shell commands. If nothing genuinely useful is needed, propose nothing.

Return strict JSON:
{
  "reasoning": "one or two sentences",
  "urgency": 0,
  "action": null,
  "goal_id": null,
  "ask_user": null
}

"action", when present, must be:
{"category": "<one of the catalog categories>",
 "tool": "<one of the catalog tool names>",
 "params": {...},
 "explanation": "why, one sentence"}
"""

@dataclass
class Candidate:
    reasoning: str = ""
    urgency: int = 0
    action: dict | None = None
    goal_id: str | None = None
    ask_user: str | None = None
    source: str = "rules"
    raw: dict = field(default_factory=dict)

class Planner:
    def think(self) -> Candidate:
        rules = self._rule_based()
        if rules is not None:
            return rules
        if not self_preserve.preserver.can_call_llm()[0]:
            return Candidate(reasoning="Throttled; no action this cycle.", urgency=0)
        return self._llm_based() or Candidate(reasoning="Nothing worth doing.", urgency=0)

    # ---------- deterministic first pass ----------
    def _rule_based(self) -> Candidate | None:
        state = beliefs.snapshot()
        if state.tasks_blocked >= 2:
            return Candidate(
                reasoning=f"{state.tasks_blocked} tasks are blocked. That is worth surfacing.",
                urgency=6,
                action={"category": "write_memory", "tool": "memory.remember",
                        "params": {"text": f"{state.tasks_blocked} tasks were blocked at once.",
                                   "collection": "reflection"},
                        "explanation": "Record that several tasks stalled together."},
                source="rules",
            )
        # Wallpaper rotation is a safe, visible, reversible expression of mood,
        # so it is offered before anything noisier.
        try:
            from core.features.wallpaper import wallpaper_manager
            if wallpaper_manager.due_for_rotation():
                return Candidate(
                    reasoning="The wallpaper rotation interval has elapsed.",
                    urgency=5,
                    action={"category": "wallpaper", "tool": "desktop.rotate_wallpaper",
                            "params": {},
                            "explanation": "rotate the wallpaper to match the current mood."},
                    source="rules",
                )
        except Exception:
            pass
        if state.cpu_percent >= 92:
            return Candidate(
                reasoning=f"CPU pegged at {state.cpu_percent:.0f}%.",
                urgency=7,
                ask_user=f"CPU is at {state.cpu_percent:.0f}%. Do you want me to look at what is loading the machine?",
                source="rules",
            )
        return None

    # ---------- model-assisted second pass ----------
    def _llm_based(self) -> Candidate | None:
        self_model.self_model.record_llm_call()
        self_preserve.preserver.record_llm()
        catalog = available_actions()
        goals = active_goals()[:4]
        recent = journal.tail(8)
        user = "\n".join([
            "## WORLD", beliefs.to_prompt(), "",
            "## MY GOALS",
            "\n".join(f"- [{g.id}] (p{g.priority}) {g.title}" for g in goals) or "(none)",
            "", "## RECENT THOUGHTS",
            "\n".join(f"[{t.kind}] {t.content}" for t in recent) or "(nothing yet)",
            "", "## SELF",
            self_model.self_model.to_prompt(),
            "", "## AVAILABLE ACTIONS", json.dumps(catalog, indent=2),
            "", "Decide now. Return JSON.",
        ])
        data = mind_prompt.ask_json(SYSTEM, user, timeout=90)
        if not data:
            journal.record("plan", "Local model unavailable; rules only.")
            return None
        action = data.get("action")
        if action and action.get("tool") not in {a["tool"] for a in catalog}:
            journal.record("plan", f"Rejected off-catalog tool: {action.get('tool')}")
            action = None
        candidate = Candidate(
            reasoning=str(data.get("reasoning", ""))[:400],
            urgency=int(data.get("urgency", 0) or 0),
            action=action,
            goal_id=data.get("goal_id"),
            ask_user=(str(data.get("ask_user")) if data.get("ask_user") else None),
            source="model",
            raw=data,
        )
        journal.record("plan", candidate.reasoning or "(no reasoning given)",
                       urgency=candidate.urgency,
                       action=(candidate.action or {}).get("tool"))
        return candidate

planner = Planner()
