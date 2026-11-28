from core.data.providers.base import BaseProvider
from core.data import memory_manager
class MemoryProvider(BaseProvider):
    topic = "memory.snapshot"
    interval_sec = 5.0
    def fetch(self) -> dict:
        payload = {"items": memory_manager.list_all(), "stats": memory_manager.stats()}
        try:
            from core.mind import consolidation
            payload["timeline"] = consolidation.timeline()
        except Exception:
            payload["timeline"] = {}
        return payload
