from __future__ import annotations
from datetime import datetime
from core.data.providers.base import BaseProvider
from core.data import workspace
class WorkspaceProvider(BaseProvider):
    topic = "workspace.snapshot"
    interval_sec = 3.0
    def fetch(self) -> dict:
        return {"projects": workspace.list_projects(), "tasks": workspace.list_tasks(), "events": workspace.list_events(), "updated_at": datetime.now().isoformat(timespec="seconds")}
