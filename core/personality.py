"""Small, local-only personality preferences shared by chat surfaces."""
from __future__ import annotations

import json
from core.paths import data_path

_PATH = data_path("config", "personality.json")
_PRESETS = {
    "professional": {"formality": 75, "humor": 10, "proactivity": 35, "length": 45},
    "friendly": {"formality": 35, "humor": 35, "proactivity": 55, "length": 45},
    "technical": {"formality": 60, "humor": 5, "proactivity": 35, "length": 70},
    "minimal": {"formality": 55, "humor": 0, "proactivity": 20, "length": 15},
    "classic jarvis": {"formality": 70, "humor": 20, "proactivity": 50, "length": 40},
}
_DEFAULT = {"preset": "classic jarvis", **_PRESETS["classic jarvis"], "speech_rate": 100}


def get_settings() -> dict:
    try:
        value = json.loads(_PATH.read_text(encoding="utf-8"))
        if isinstance(value, dict):
            result = dict(_DEFAULT)
            result.update(value)
            result["preset"] = result["preset"] if result["preset"] in _PRESETS else "classic jarvis"
            for key in ("formality", "humor", "proactivity", "length"):
                result[key] = max(0, min(100, int(result.get(key, _DEFAULT[key]))))
            result["speech_rate"] = max(70, min(130, int(result.get("speech_rate", 100))))
            return result
    except (OSError, ValueError, TypeError):
        pass
    return dict(_DEFAULT)


def save_settings(value: dict) -> dict:
    preset = str(value.get("preset") or "classic jarvis").lower()
    if preset not in _PRESETS:
        return {"ok": False, "error": "Choose a listed personality preset."}
    result = {"preset": preset}
    for key in ("formality", "humor", "proactivity", "length"):
        try:
            result[key] = max(0, min(100, int(value.get(key, _PRESETS[preset][key]))))
        except (TypeError, ValueError):
            return {"ok": False, "error": f"Invalid {key} setting."}
    try:
        result["speech_rate"] = max(70, min(130, int(value.get("speech_rate", 100))))
    except (TypeError, ValueError):
        return {"ok": False, "error": "Invalid speech rate setting."}
    _PATH.parent.mkdir(parents=True, exist_ok=True)
    _PATH.write_text(json.dumps(result, indent=2), encoding="utf-8")
    return {"ok": True, **result}


def instructions() -> str:
    value = get_settings()
    length = value["length"]
    response_length = ("very concise: usually one or two sentences" if length < 30 else
                       "concise, adding detail when the question needs it" if length < 70 else
                       "thorough when useful, while avoiding repetition")
    tone = ("formal and polished" if value["formality"] >= 70 else
            "relaxed but respectful" if value["formality"] < 35 else
            "professional and conversational")
    humor = ("Use occasional subtle wit when it fits." if value["humor"] >= 50 else
             "Keep humor rare and understated." if value["humor"] > 10 else
             "Avoid jokes unless the user invites them.")
    proactivity = ("Offer a useful next step when one is clearly relevant." if value["proactivity"] >= 60 else
                   "Stay focused on the request; add a next step only when helpful.")
    return ("[JARVIS RESPONSE STYLE]\n"
            f"Sound intelligent, calm, confident, respectful, technically capable and {tone}. "
            f"Be {response_length}. {humor} {proactivity} "
            "Use conversation history for follow-ups, do not repeat completed explanations, "
            "give honest progress and admit uncertainty. Never claim an action or measurement "
            "succeeded unless the connected tool confirmed it.")


def apply(base: str) -> str:
    return str(base or "").strip() + "\n\n" + instructions()
