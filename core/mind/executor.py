# PILLAR 4 (execution half) - run approved mind actions against the real app.
from __future__ import annotations
import logging
import time
from dataclasses import dataclass
from core.mind import journal
from core.mind import self_model

log = logging.getLogger(__name__)

@dataclass
class ActionResult:
    success: bool
    output: str = ""
    error: str = ""

class Executor:
    """Routes mind actions to the real JARVIS subsystems.

    Only categories in the catalog's safe set can be dispatched. Anything
    communication-related is never executed here: it is surfaced to the user.
    """

    def __init__(self, plugin_registry=None, ui=None) -> None:
        self.registry = plugin_registry
        self.ui = ui

    # ---------- dispatch ----------
    def run(self, action: dict) -> ActionResult:
        tool = str((action or {}).get("tool", ""))
        params = (action or {}).get("params", {}) or {}
        journal.record("act", f"Running {tool}", params=params)
        started = time.time()
        try:
            output = self._dispatch(tool, params)
            self._track(tool, True, started)
            journal.record("act", f"{tool} ok: {str(output)[:160]}", success=True)
            return ActionResult(True, str(output or ""))
        except Exception as exc:
            self._track(tool, False, started)
            journal.record("act", f"{tool} failed: {exc}", success=False)
            return ActionResult(False, "", str(exc))

    def _track(self, tool: str, success: bool, started: float) -> None:
        try:
            self_model.self_model.record_use(tool, success, (time.time() - started) * 1000)
        except Exception:
            pass

    # ---------- real dispatch table ----------
    def _dispatch(self, tool: str, params: dict):
        if tool == "tasks.list":
            from core.data import workspace
            rows = workspace.list_tasks()
            return "\n".join(f"- [{r.get('status')}] {r.get('title')}" for r in rows) or "No tasks."
        if tool == "tasks.create":
            from core.data import workspace
            return workspace.create_task(title=params.get("title", "Untitled"),
                                         severity=str(params.get("severity", "MEDIUM")))
        if tool == "tasks.set_status":
            from core.data import workspace
            return workspace.update_task_status(str(params.get("task_id", "")),
                                                str(params.get("status", "DONE")))
        if tool == "memory.remember":
            from core.data import memory_manager
            return memory_manager.remember(str(params.get("text", "")),
                                           str(params.get("collection", "notes")))
        if tool == "memory.recall":
            from core.data import memory_manager
            limit = int(params.get("limit", 20) or 20)
            rows = memory_manager.list_all()[:limit]
            return "\n".join(f"- {r['category']}/{r['key']}: {r['value']}" for r in rows) or "Nothing stored."
        if tool == "calendar.upcoming":
            from core.data import workspace
            events = workspace.list_events(days_ahead=int(params.get("days", 7) or 7))
            return "\n".join(f"- {e.get('event_date','')} {e.get('event_time','')} {e.get('title','')}" for e in events) or "No events."
        if tool == "system.snapshot":
            from actions.system_monitor import get_system_status
            return str(get_system_status())
        if tool == "python.eval":
            from core.mind.safe_python import run_python
            code = str(params.get("code", ""))
            result = run_python(code, timeout=int(params.get("timeout", 10) or 10))
            if result.ok:
                return result.output or "(the program produced no output)"
            # The error string goes back to the model, which is what lets the
            # self-correction pillar retry with a fixed program.
            raise ValueError(f"sandbox: {result.error}")
        if tool == "desktop.rotate_wallpaper":
            # The mood is the mind's own state, so a wallpaper change is a
            # visible expression of it rather than a random shuffle.
            from core.features.wallpaper import wallpaper_manager
            from core.mind.self_model import self_model
            return wallpaper_manager.rotate(self_model.state.mood or "attentive")
        if tool == "goal.create":
            from core.mind import goals
            goal = goals.create(title=str(params.get("title", "Untitled goal")),
                                why=str(params.get("why", "Self-directed")),
                                priority=int(params.get("priority", 5) or 5),
                                source="jarvis")
            return f"Goal created: {goal.title}"
        if tool == "goal.note":
            from core.mind import goals
            goals.add_note(str(params.get("goal_id", "")), str(params.get("note", "")))
            return "Goal note recorded."
        if tool == "notify.speak":
            text = str(params.get("text", "")).strip()
            if self.ui and text:
                self.ui.write_log(f"MIND: {text}")
            return f"Notified user: {text}"
        if self.registry is not None and self.registry.has(tool):
            return self.registry.run(tool, params, player=self.ui) or "Done."
        raise ValueError(f"No mind executor route for '{tool}'")

executor_dispatch_note = "Communication tools (send_message) are never routed here."
