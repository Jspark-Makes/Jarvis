"""
JARVIS Plugin — Task & Project Manager.
Allows JARVIS to create, complete, list, and delete tasks and projects with priority and scheduling.
"""

from memory.db_manager import (
    add_task,
    list_tasks,
    complete_task,
    delete_task,
    add_project,
    list_projects,
)

PLUGIN = {
    "name": "task_project_manager",
    "description": (
        "Manages user tasks, approximate duration estimates, to-do lists, and ongoing projects. "
        "Use this tool when the user asks to add a task, mark a task as completed, "
        "show or list tasks, delete a task, create a project, or list projects. "
        "Triggers: 'add task [title]', 'create task [title]', 'complete task [title]', "
        "'list my tasks', 'what are my tasks', 'create project [name]', 'list projects'."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": ["add_task", "complete_task", "delete_task", "list_tasks", "add_project", "list_projects"],
                "description": "The action to perform.",
            },
            "title": {
                "type": "STRING",
                "description": "Title of the task or project name.",
            },
            "description": {
                "type": "STRING",
                "description": "Optional details or description.",
            },
            "priority": {
                "type": "STRING",
                "enum": ["Low", "Medium", "High", "Critical"],
                "description": "Priority level (default: Medium).",
            },
            "due_date": {
                "type": "STRING",
                "description": "Due date in YYYY-MM-DD or readable format.",
            },
            "estimated_minutes": {
                "type": "INTEGER",
                "description": "Approximate time this task should take, in minutes (defaults to 30).",
            },
            "status": {
                "type": "STRING",
                "enum": ["Pending", "Completed"],
                "description": "Filter by status when listing tasks.",
            },
        },
        "required": ["action"],
    },
}

def run(parameters: dict, player=None, session_memory=None) -> str:
    action = (parameters.get("action") or "list_tasks").lower().strip()
    title = (parameters.get("title") or "").strip()
    description = (parameters.get("description") or "").strip()
    priority = (parameters.get("priority") or "Medium").capitalize()
    due_date = (parameters.get("due_date") or "").strip()
    status = parameters.get("status")
    estimated_minutes = parameters.get("estimated_minutes", 30)

    if action == "add_task":
        if not title:
            return "Sir, please provide a title for the task."
        try:
            t = add_task(
                title=title,
                description=description,
                priority=priority,
                due_date=due_date,
                estimated_minutes=estimated_minutes,
            )
        except ValueError as exc:
            return str(exc)
        msg = (
            f"Task #{t['id']} '{t['title']}' created with [{t['priority']}] priority "
            f"and an estimated {t['estimated_minutes']} minutes."
        )
        if player:
            try: player.write_log(f"TASK: Added '{title}'")
            except Exception: pass
        return msg

    elif action == "complete_task":
        if not title:
            return "Sir, please specify which task to mark as completed."
        if complete_task(title):
            if player:
                try: player.write_log(f"TASK: Completed '{title}'")
                except Exception: pass
            return f"Task '{title}' has been marked as Completed."
        return f"Could not find any pending task matching '{title}'."

    elif action == "delete_task":
        if not title:
            return "Sir, please specify which task to delete."
        if delete_task(title):
            return f"Task '{title}' has been removed from your list."
        return f"Could not find task '{title}' to delete."

    elif action == "list_tasks":
        tasks = list_tasks(status=status)
        if not tasks:
            return "You have no tasks on record." if not status else f"No {status.lower()} tasks found."
        lines = []
        for t in tasks[:15]:
            icon = "✅" if t["status"] == "Completed" else "⏳"
            due = f" (Due: {t['due_date']})" if t.get("due_date") else ""
            estimate = int(t.get("estimated_minutes") or 30)
            lines.append(
                f"{icon} #{t['id']} [{t['priority']}] {t['title']} "
                f"(Est. {estimate} min){due}"
            )
        return "Your Tasks:\n" + "\n".join(lines)

    elif action == "add_project":
        if not title:
            return "Sir, please provide a name for the new project."
        p = add_project(name=title, description=description, priority=priority, end_date=due_date)
        return f"Project #{p['id']} '{p['name']}' has been initialized in Planning status."

    elif action == "list_projects":
        projs = list_projects()
        if not projs:
            return "No active projects found."
        lines = []
        for p in projs[:10]:
            lines.append(f"📁 #{p['id']} [{p['priority']}] {p['name']} — Status: {p['status']}")
        return "Active Projects:\n" + "\n".join(lines)

    return f"Unknown task action: '{action}'."
