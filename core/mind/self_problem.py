# PILLAR 3 - decompose a problem into ordered, tool-backed steps.
from __future__ import annotations
import json
import logging
from dataclasses import dataclass, field
from core.mind import journal
from core.mind import prompt as mind_prompt

log = logging.getLogger(__name__)

SYSTEM = """Break a problem into ATOMIC steps, each solvable by one tool call.

Return strict JSON:
{"problem_summary": "...",
 "steps": [{"n": 1, "goal": "...", "tool": "tool.name", "params": {}, "depends_on": []}],
 "success_criteria": "..."}

Use {{step_N_output}} when a step needs an earlier step's result.
Maximum 6 steps. Prefer fewer. You may only use the tools listed by the caller."""

@dataclass
class Step:
    n: int
    goal: str
    tool: str
    params: dict = field(default_factory=dict)
    depends_on: list = field(default_factory=list)

@dataclass
class Plan:
    summary: str
    steps: list
    success_criteria: str = ""

class ProblemSolver:
    def decompose(self, problem: str, tool_names: list[str]) -> Plan:
        user = f"## PROBLEM\n{problem}\n\n## ALLOWED TOOLS\n" + "\n".join(f"- {t}" for t in tool_names)
        data = mind_prompt.ask_json(SYSTEM, user, timeout=90)
        steps = []
        for raw in (data or {}).get("steps", [])[:6]:
            tool = raw.get("tool")
            if tool not in tool_names:
                continue
            steps.append(Step(int(raw.get("n", len(steps) + 1)), str(raw.get("goal", "")),
                              tool, raw.get("params", {}) or {}, raw.get("depends_on", []) or []))
        plan = Plan(str((data or {}).get("problem_summary", problem)), steps,
                    str((data or {}).get("success_criteria", "")))
        journal.record("plan", f"Decomposed '{problem[:80]}' into {len(steps)} steps")
        return plan

    @staticmethod
    def _resolve(params: dict, completed: dict) -> dict:
        def substitute(value):
            if isinstance(value, str) and "{{step_" in value:
                for n, output in completed.items():
                    value = value.replace(f"{{step_{n}_output}}}}", output)
            return value
        return {k: substitute(v) for k, v in (params or {}).items()}

    def execute_plan(self, plan: Plan, executor) -> dict:
        completed: dict = {}
        pending = {s.n: s for s in plan.steps}
        while pending:
            ready = [s for s in pending.values() if all(d in completed for d in s.depends_on)]
            if not ready:
                journal.record("act", "Plan deadlock: unmet dependencies.")
                return {"success": False, "error": "plan deadlock"}
            for step in ready:
                action = {"tool": step.tool, "params": self._resolve(step.params, completed)}
                result = executor.run(action)
                if not result.success:
                    journal.record("act", f"Step {step.n} failed: {result.error[:120]}")
                    return {"success": False, "failed_at": step.n, "error": result.error}
                completed[step.n] = result.output
                journal.record("act", f"Step {step.n} ok: {step.goal[:80]}")
                pending.pop(step.n, None)
        return {"success": True, "outputs": completed}

solver = ProblemSolver()
