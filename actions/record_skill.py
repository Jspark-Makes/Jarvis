"""
record_skill — let JARVIS write down a procedure it worked out.

This is the "self-improving" half of the skills layer. When a multi-step task
succeeds and the steps were not obvious, the model can save them here. Next
session those steps ride in the system prompt (see core/skills.py) and the task
gets done in fewer turns.

WHAT IT DELIBERATELY IS NOT
---------------------------
It does not write executable code, and it cannot register a tool. The output is a
markdown file that is injected as advice. That is the whole safety argument: a
skill changes what the model *reads*, never what JARVIS is *able* to do. A plugin
is a capability and is gated as one; this is a note.

It also refuses to overwrite by default. A silently replaced procedure is one the
user still believes is in force.
"""
from core import skills


PLUGIN = {
    "name": "record_skill",
    "description": (
        "Save a reusable step-by-step procedure for a task you just figured out, so "
        "future sessions follow it directly. Use this ONLY after completing a "
        "genuinely multi-step task whose steps were not obvious — for example an "
        "unusual file layout, a specific order of operations that matters, or a "
        "workaround you discovered. Do NOT use it for one-off requests, for facts "
        "about the user (use save_memory for that), or for anything you already do "
        "in a single tool call. Do NOT use it to record preferences, names, or "
        "personal details — those belong in memory."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "name": {
                "type": "STRING",
                "description": "Short snake_case identifier, e.g. 'deploy_static_site'.",
            },
            "description": {
                "type": "STRING",
                "description": "One line describing when this procedure applies.",
            },
            "instructions": {
                "type": "STRING",
                "description": (
                    "The procedure itself, as short numbered or bulleted steps. "
                    "Name the actual tools to call and the order to call them in. "
                    "Keep it tight — a few hundred characters, not an essay."
                ),
            },
            "triggers": {
                "type": "STRING",
                "description": "Comma-separated words or phrases that should bring this procedure to mind.",
            },
            "overwrite": {
                "type": "BOOLEAN",
                "description": (
                    "Set true ONLY when the user has explicitly asked to replace an "
                    "existing skill of the same name. Leave false otherwise."
                ),
            },
        },
        "required": ["name", "instructions"],
    },
    "permissions": ["filesystem:write"],
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    try:
        name         = str(parameters.get("name", "") or "")
        description  = str(parameters.get("description", "") or "")
        instructions = str(parameters.get("instructions", "") or "")
        triggers_raw = parameters.get("triggers", "") or ""
        overwrite    = bool(parameters.get("overwrite", False))

        if isinstance(triggers_raw, list):
            triggers = [str(t) for t in triggers_raw]
        else:
            triggers = [t.strip() for t in str(triggers_raw).split(",") if t.strip()]

        result = skills.write_skill(
            name=name,
            description=description,
            instructions=instructions,
            triggers=triggers,
            overwrite=overwrite,
        )
    except Exception as e:
        return f"Sir, I could not record that procedure: {e}"

    if player:
        try:
            player.write_log(f"JARVIS: {result}")
        except Exception:
            pass
    return result