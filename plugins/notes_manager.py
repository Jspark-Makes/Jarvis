"""
JARVIS Plugin — Notes & Knowledge Base.
Allows JARVIS to record notes, thoughts, snippets, ideas, and search or delete them.
"""

from memory.db_manager import (
    add_note,
    search_notes,
    delete_note,
)

PLUGIN = {
    "name": "notes_manager",
    "description": (
        "Manages personal and work notes, ideas, meeting memos, and snippets. "
        "Use this tool when the user says: 'take a note', 'save note', 'write a note', "
        "'search notes for [query]', 'show my notes', 'delete note [title]'."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": ["add", "search", "list", "delete"],
                "description": "Action to perform: add, search, list, or delete.",
            },
            "title": {
                "type": "STRING",
                "description": "Title or headline of the note.",
            },
            "content": {
                "type": "STRING",
                "description": "Content of the note when adding.",
            },
            "category": {
                "type": "STRING",
                "description": "Category (Personal, Work, Ideas, Study, Meeting).",
            },
            "query": {
                "type": "STRING",
                "description": "Keyword to search within notes.",
            },
            "pinned": {
                "type": "BOOLEAN",
                "description": "Whether to pin the note to the top.",
            },
        },
        "required": ["action"],
    },
}

def run(parameters: dict, player=None, session_memory=None) -> str:
    action = (parameters.get("action") or "list").lower().strip()
    title = (parameters.get("title") or "").strip()
    content = (parameters.get("content") or "").strip()
    category = (parameters.get("category") or "Personal").strip()
    query = (parameters.get("query") or "").strip()
    pinned = bool(parameters.get("pinned", False))

    if action == "add":
        if not title and not content:
            return "Sir, please provide at least a title or content for the note."
        if not title:
            title = content[:30] + ("..." if len(content) > 30 else "")
        n = add_note(title=title, content=content, category=category, pinned=pinned)
        if player:
            try: player.write_log(f"NOTE: Saved '{title}' [{category}]")
            except Exception: pass
        return f"Note #{n['id']} '{n['title']}' saved under [{n['category']}]."

    elif action in ("search", "list"):
        search_q = query or (title if action == "search" else "")
        notes = search_notes(query=search_q)
        if not notes:
            return f"No notes found matching '{search_q}'." if search_q else "You have no saved notes."
        lines = []
        for n in notes[:10]:
            pin = "📌 " if n.get("pinned") else ""
            lines.append(f"{pin}#{n['id']} [{n['category']}] {n['title']}: {n['content'][:80]}...")
        return ("Found Notes:\n" if search_q else "Your Notes:\n") + "\n".join(lines)

    elif action == "delete":
        target = title or query
        if not target:
            return "Sir, please specify which note to delete."
        if delete_note(target):
            return f"Note '{target}' deleted successfully."
        return f"Could not find any note matching '{target}' to delete."

    return f"Unknown note action: '{action}'."
