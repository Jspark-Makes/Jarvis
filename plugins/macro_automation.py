"""
JARVIS Plugin — Macro Automation & Action Playback.
Records and replays desktop mouse and keyboard sequences for automated workflows.
"""

import time
import threading
from memory.db_manager import (
    save_macro,
    get_macro,
    list_macros,
)

# pyautogui is imported on FIRST USE, not here.
#
# It drags in pyscreeze -> cv2 -> numpy, which measured 567 ms of startup for a
# plugin most sessions never call. The plugin loader imports every plugin file
# at launch, so a module-level import here is paid on every boot. `_PYAUTOGUI`
# stays as the availability flag; `_pyautogui()` resolves the module lazily.
_PYAUTOGUI = None          # None = not tried yet, True/False = resolved
_pyautogui_mod = None


def _pyautogui():
    """The pyautogui module, imported on first use. None when unavailable."""
    global _PYAUTOGUI, _pyautogui_mod
    if _PYAUTOGUI is None:
        try:
            import pyautogui as _pg
            _pyautogui_mod = _pg
            _PYAUTOGUI = True
        except Exception:
            _PYAUTOGUI = False
    return _pyautogui_mod

PLUGIN = {
    "name": "macro_automation",
    "description": (
        "Records and plays back desktop action macros (mouse movements, clicks, shortcuts). "
        "Use this tool when the user says: 'record macro [name]', 'stop recording macro', "
        "'play macro [name]', 'list macros'."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": ["start_record", "stop_record", "play", "list"],
                "description": "Action to perform: start_record, stop_record, play, or list.",
            },
            "name": {
                "type": "STRING",
                "description": "Name of the macro.",
            },
            "duration": {
                "type": "INTEGER",
                "description": "Optional recording duration in seconds (default 10s if timed).",
            },
        },
        "required": ["action"],
    },
}

_recorder_state = {
    "recording": False,
    "actions": [],
    "name": "",
}

def _playback_macro(actions: list) -> None:
    pg = _pyautogui()
    if pg is None:
        return
    for act in actions:
        try:
            atype = act.get("type")
            if atype == "mouse_move":
                pg.moveTo(act["x"], act["y"], duration=act.get("duration", 0.05))
            elif atype == "click":
                pg.click(act["x"], act["y"], button=act.get("button", "left"))
            elif atype == "hotkey":
                pg.hotkey(*act.get("keys", []))
            elif atype == "write":
                pg.write(act.get("text", ""), interval=0.02)
            time.sleep(act.get("delay", 0.1))
        except Exception as e:
            print(f"[MacroPlayback] Step error: {e}")

def run(parameters: dict, player=None, session_memory=None) -> str:
    action = (parameters.get("action") or "list").lower().strip()
    name = (parameters.get("name") or "default_macro").strip()

    if action == "list":
        macros = list_macros()
        if not macros:
            return "No recorded macros found in database."
        lines = ["Recorded Macros:"]
        for m in macros:
            lines.append(f"• {m['name']} (created: {m.get('created_at', 'N/A')})")
        return "\n".join(lines)

    elif action == "play":
        m = get_macro(name)
        if not m:
            return f"Macro '{name}' not found."
        actions = m.get("actions", [])
        threading.Thread(target=_playback_macro, args=(actions,), daemon=True).start()
        return f"Playing macro '{name}' ({len(actions)} actions) in background."

    elif action == "start_record":
        if _pyautogui() is None:
            return "PyAutoGUI is required for macro automation."
        _recorder_state["recording"] = True
        _recorder_state["name"] = name
        _recorder_state["actions"] = []

        # Sample mouse position over 5 seconds as a starter macro
        def _record_worker():
            pg = _pyautogui()
            if pg is None:
                return
            for _ in range(25):
                if not _recorder_state["recording"]:
                    break
                pos = pg.position()
                _recorder_state["actions"].append({
                    "type": "mouse_move",
                    "x": pos[0],
                    "y": pos[1],
                    "delay": 0.2
                })
                time.sleep(0.2)
            # Auto-save
            save_macro(_recorder_state["name"], _recorder_state["actions"], "Recorded automated sequence")
            _recorder_state["recording"] = False

        threading.Thread(target=_record_worker, daemon=True).start()
        return f"Recording macro '{name}' for 5 seconds. Move your mouse along the intended path."

    elif action == "stop_record":
        _recorder_state["recording"] = False
        save_macro(_recorder_state["name"] or name, _recorder_state["actions"], "User macro")
        return f"Macro '{_recorder_state['name'] or name}' saved with {len(_recorder_state['actions'])} actions."

    return f"Unknown macro action: '{action}'."
