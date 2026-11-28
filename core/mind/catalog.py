# PILLAR 4 (selection half) - the catalog of actions the mind may consider.
from __future__ import annotations

def available_actions() -> list[dict]:
    return [
        {"category": "read_memory", "tool": "memory.recall",
         "description": "List what JARVIS currently remembers",
         "params": {"limit": "int"}},
        {"category": "read_calendar", "tool": "calendar.upcoming",
         "description": "List upcoming calendar events",
         "params": {"days": "int"}},
        {"category": "read_system_stats", "tool": "system.snapshot",
         "description": "Snapshot CPU, RAM and process load",
         "params": {}},
        {"category": "read_files", "tool": "tasks.list",
         "description": "List open tasks",
         "params": {}},
        {"category": "create_goal", "tool": "goal.create",
         "description": "Record a goal JARVIS decided to pursue",
         "params": {"title": "str", "why": "str", "priority": "int 1-10"}},
        {"category": "create_goal", "tool": "goal.note",
         "description": "Attach a progress note to an existing goal",
         "params": {"goal_id": "str", "note": "str"}},
        {"category": "update_task_status", "tool": "tasks.set_status",
         "description": "Move a task to a new status",
         "params": {"task_id": "str", "status": "TODO|IN_PROGRESS|BLOCKED|DONE"}},
        {"category": "create_task", "tool": "tasks.create",
         "description": "Create a task the user will see on the board",
         "params": {"title": "str", "severity": "LOW|MEDIUM|HIGH|CRITICAL"}},
        {"category": "write_memory", "tool": "memory.remember",
         "description": "Save a durable fact to long-term memory",
         "params": {"text": "str", "collection": "str"}},
        {"category": "wallpaper", "tool": "desktop.rotate_wallpaper",
         "description": "Change the desktop wallpaper to match the current mood or time of day",
         "params": {}},
        {"category": "compute", "tool": "python.eval",
         "description": "Run a short Python program to compute, parse or transform data",
         "params": {"code": "str"}},
    ]

def tool_names() -> list[str]:
    return [a["tool"] for a in available_actions()]
