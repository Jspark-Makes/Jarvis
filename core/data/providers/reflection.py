from core.data.providers.base import BaseProvider
from memory.db_manager import list_tasks
class ReflectionProvider(BaseProvider):
    topic = "reflection.snapshot"
    interval_sec = 30.0
    def fetch(self) -> dict:
        tasks = list_tasks()
        done = sum(1 for t in tasks if t.get('status') == 'Completed')
        return {"week_label": "Current week", "generated_at": __import__('time').time(), "tasks_created": len(tasks), "tasks_completed": done, "summary_text": f"{done} of {len(tasks)} tasks completed."}
