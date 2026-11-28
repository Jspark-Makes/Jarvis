from core.data.providers.base import BaseProvider
import time
class ActivityProvider(BaseProvider):
    topic = "activity.current"
    interval_sec = 3.0
    def fetch(self) -> dict:
        return {"current_app": "JARVIS", "current_title": "Command Center", "session_seconds": time.monotonic()}
