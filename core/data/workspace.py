"Backend-owned CRUD facade for the existing SQLite workspace store."""
from __future__ import annotations
import time
import uuid
from memory.db_manager import (
    list_tasks as _list_tasks, list_projects as _list_projects,
    list_events as _list_events, add_task, delete_task, complete_task,
)

def list_tasks() -> list[dict]:
    rows = _list_tasks()
    return [{**row, "status": "DONE" if row.get("status") == "Completed" else "TODO"} for row in rows]

def list_projects() -> list[dict]:
    return _list_projects()

def list_events(days_ahead: int = 7) -> list[dict]:
    return _list_events()

def create_task(
    title: str,
    severity: str = "MEDIUM",
    status: str = "TODO",
    estimated_minutes: int = 30,
    **kwargs,
) -> str:
    row = add_task(
        title=title,
        description=kwargs.get("description", ""),
        priority=severity.title(),
        due_date=kwargs.get("due_label", ""),
        estimated_minutes=estimated_minutes,
    )
    return str(row["id"])

def update_task_status(task_id: str, status: str) -> bool:
    if status == "DONE": return complete_task(task_id)
    return False

def update_task_title(task_id: str, title: str) -> bool:
    from memory.db_manager import update_task_title as _update
    return _update(int(task_id), title)

def delete_workspace_task(task_id: str) -> bool:
    return delete_task(task_id)

def create_project(name: str, category: str = "Personal", description: str = "") -> str:
    from memory.db_manager import add_project
    return str(add_project(name=name, description=description, priority="Medium")["id"])
