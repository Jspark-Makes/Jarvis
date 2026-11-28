# Post-action reflection - persist a lesson when an action is worth remembering.
from __future__ import annotations
import json
from core.mind import journal
from core.mind import prompt as mind_prompt
from core.mind.executor import ActionResult
from core.mind.goals import add_note

SYSTEM = """You evaluate a single autonomous action JARVIS just took.
Return strict JSON:
{"worth_it": true,
 "learned": "one-sentence lesson or empty",
 "remember": "durable fact to store or empty"}"""

class Reflector:
    def reflect(self, action: dict, result: ActionResult, goal_id: str | None = None) -> None:
        if not result.success:
            journal.record("reflect", f"Action failed: {result.error[:160]}")
            return
        if not action:
            return
        payload = json.dumps({
            "action": action,
            "result": {"success": result.success, "output": result.output[:400]},
            "goal_id": goal_id,
        })
        data = mind_prompt.ask_json(SYSTEM, payload, timeout=45)
        if not data:
            return
        if data.get("learned"):
            journal.record("reflect", str(data["learned"])[:240],
                           worth_it=bool(data.get("worth_it")))
        remember = str(data.get("remember") or "").strip()
        if remember:
            try:
                from core.data import memory_manager
                memory_manager.remember(remember, "reflection")
            except Exception:
                pass
        if goal_id and data.get("worth_it"):
            try:
                add_note(goal_id, f"Action '{action.get('tool')}' was worth it.")
            except Exception:
                pass

reflector = Reflector()
