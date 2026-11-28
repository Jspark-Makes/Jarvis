from core.data.providers.base import BaseProvider
from memory.db_manager import list_events
class ScheduleProvider(BaseProvider):
    topic = "schedule.snapshot"
    interval_sec = 10.0
    def fetch(self) -> dict:
        return {"events": list_events(), "updated_at": __import__('time').time()}
