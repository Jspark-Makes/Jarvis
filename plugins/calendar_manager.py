"""
JARVIS Plugin — Calendar & Schedule Manager.
Allows JARVIS to record calendar events, appointments, and list upcoming schedules.
"""

from datetime import datetime, timedelta
from memory.db_manager import (
    add_event,
    list_events,
)

PLUGIN = {
    "name": "calendar_manager",
    "description": (
        "Manages calendar events, appointments, meetings, and upcoming schedules. "
        "Use this tool when the user says: 'add event to calendar', 'schedule meeting', "
        "'what is on my calendar', 'show upcoming events', 'check calendar for today'."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": ["add", "list_today", "list_upcoming", "list_all"],
                "description": "Action to perform.",
            },
            "title": {
                "type": "STRING",
                "description": "Event or meeting title.",
            },
            "date": {
                "type": "STRING",
                "description": "Date of event in YYYY-MM-DD or readable format (defaults to today).",
            },
            "time": {
                "type": "STRING",
                "description": "Time in HH:MM format (e.g. 14:30).",
            },
            "description": {
                "type": "STRING",
                "description": "Optional notes or details about the event.",
            },
        },
        "required": ["action"],
    },
}

def run(parameters: dict, player=None, session_memory=None) -> str:
    action = (parameters.get("action") or "list_today").lower().strip()
    title = (parameters.get("title") or "").strip()
    ev_date = (parameters.get("date") or "").strip()
    ev_time = (parameters.get("time") or "09:00").strip()
    desc = (parameters.get("description") or "").strip()

    today_str = datetime.now().strftime("%Y-%m-%d")

    if action == "add":
        if not title:
            return "Sir, please specify the title for the calendar event."
        target_date = ev_date or today_str
        ev = add_event(title=title, event_date=target_date, event_time=ev_time, description=desc)
        if player:
            try: player.write_log(f"CALENDAR: Scheduled '{title}' on {target_date}")
            except Exception: pass
        return f"Event '{ev['title']}' scheduled on {ev['date']} at {ev['time']}."

    elif action == "list_today":
        events = list_events(target_date=today_str)
        if not events:
            return f"You have no calendar events scheduled for today ({today_str})."
        lines = [f"📅 Events Today ({today_str}):"]
        for e in events:
            lines.append(f"• {e['event_time']} — {e['title']}" + (f" ({e['description']})" if e['description'] else ""))
        return "\n".join(lines)

    elif action in ("list_upcoming", "list_all"):
        all_events = list_events()
        if not all_events:
            return "Your calendar is completely clear."
        lines = ["📅 Upcoming Calendar Events:"]
        for e in all_events[:15]:
            lines.append(f"• [{e['event_date']} {e['event_time']}] {e['title']}")
        return "\n".join(lines)

    return f"Unknown calendar action: '{action}'."
