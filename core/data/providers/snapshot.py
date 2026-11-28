from __future__ import annotations
from dataclasses import asdict, is_dataclass
from pathlib import Path
import json
from datetime import datetime
from core.data.providers.base import BaseProvider
from memory.db_manager import list_tasks, list_projects, list_events
from memory.memory_manager import all_entries_for_ui
class WorkspaceSnapshotProvider(BaseProvider):
    topic = "workspace.snapshot"
    interval_sec = 5.0
    def fetch(self) -> dict:
        return {
            "updated_at": datetime.now().isoformat(timespec="seconds"),
            "memory": all_entries_for_ui(),
            "tasks": list_tasks(),
            "projects": list_projects(),
            "events": list_events(),
        }
