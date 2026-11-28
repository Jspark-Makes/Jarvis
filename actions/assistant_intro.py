"""Build a spoken introduction and capability examples for JARVIS."""
from __future__ import annotations

from memory.config_manager import get_assistant_name


def introduce(parameters: dict | None = None, player=None) -> str:
    """Introduce the configured assistant and optionally address someone by name."""
    params = parameters if isinstance(parameters, dict) else {}
    target_name = " ".join(str(params.get("name") or "").split())[:80]
    assistant_name = " ".join(str(get_assistant_name() or "JARVIS").split())[:50]
    greeting = f"Hello, {target_name}. " if target_name else "Hello. "
    result = (
        f"{greeting}I'm {assistant_name}, your AI assistant. I can answer questions, "
        "search the web, work with your files, create images, help control your "
        "computer, and monitor your system. For example, you can say: "
        "\"Find today's headlines,\" \"Summarize this file,\" "
        "\"Create an image of a cat,\" or \"Show my system status.\" "
        "I'll ask before actions that need your approval."
    )
    if player is not None and hasattr(player, "show_content"):
        player.show_content(f"MEET {assistant_name}", result)
    return result
