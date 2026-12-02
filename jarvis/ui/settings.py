"""
jarvis/ui/settings.py — the Settings panel backend.

WHY THIS IS A MODULE AND NOT ANOTHER BRANCH IN _handle_bridge
    `MainWindowWeb._handle_bridge` is 400+ lines because every feature ever added
    put its request/response arms inside it. Adding API keys, plugin toggles,
    permission profiles, autonomy switches and a capability table would have
    added ~200 more lines to a function that already takes seconds to read.

    So the HUD talks to ONE action, `settings_command`, with a `command` field,
    and this module answers it. ui.py keeps a five-line adapter and nothing else.

THE SHAPE OF EVERY ANSWER
    `handle(command, payload) -> dict` always returns the same envelope:

        {"ok": bool, "data": <payload>, "error": str | None}

    A UI that gets `ok: false` shows the error text; it never has to guess
    whether a reply is valid. Every command is total: an unknown command, a
    malformed payload or an exception inside an accessor all come back as
    `ok: false` with a readable message, never as an exception crossing the
    Qt thread boundary.

SECURITY RULES ENFORCED HERE
    1. **A key is never sent to the page.** `get_secrets` returns status only —
       whether it is set and where it came from. `set_secret` accepts a value
       and writes it straight to `.env`; the page never reads one back.
    2. **Blank does not mean clear.** An empty `value` on `set_secret` is
       ignored, so a form that fails to prefill cannot silently wipe a working
       key. Clearing is a separate, explicit command.
    3. **Profiles are the same table the dispatcher reads.** Writing a
       permission here calls `core.permissions.load_from_config`, so a change
       takes effect on the very next tool call — no restart, no second source
       of truth.
    4. **Autonomy defaults are read from one table.** A behaviour that is not
       in the table cannot be switched on from the UI.

WHAT TALKS TO THIS
    * `ui.py`  → `settings_command` bridge action.
    * Tests   → `handle()` directly, with a temp config dir patched in.
The HUD never imports this; the bridge does.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from core import permissions as tool_permissions
from core import secrets
from jarvis.core import registry as capability_registry
from memory import config_manager as cm

# ── Autonomous behaviour table ───────────────────────────────────────────────
# ONE source of truth for "what may run on its own". The key is what is stored
# in api_keys.json; the default is what an install gets before the user touches
# anything. Phase 8 wires the engines to these keys — this table already holds
# the switches, so the panel cannot show a toggle that does nothing.
#
#   key             config key                        default  what it does
AUTONOMY: dict[str, dict[str, Any]] = {
    "morning_brief": {
        "config": "morning_brief_enabled", "default": True, "builtin": True,
        "label": "Morning briefing",
        "detail": "Greets you, reads the date, recaps yesterday and fetches news on first boot.",
    },
    "proactive_checkins": {
        "config": "proactive_enabled", "default": True, "builtin": True,
        "label": "Proactive check-ins",
        "detail": "Occasional context-aware remarks about what you are working on.",
    },
    "topic_monitor": {
        "config": "monitor_enabled", "default": True, "builtin": True,
        "label": "Topic monitoring",
        "detail": "Watches the topics you chose and mentions genuinely new headlines.",
    },
    "update_check": {
        "config": "update_check_enabled", "default": True, "builtin": True,
        "label": "Update check",
        "detail": "Checks a release manifest at launch. One request, no telemetry.",
    },
    "autostart_boot": {
        "config": "autostart_enabled", "default": False, "builtin": False,
        "label": "Start JARVIS at Windows login",
        "detail": "Registers JARVIS with the OS startup mechanism.",
    },
    "skill_writing": {
        "config": "record_skills_enabled", "default": True, "builtin": True,
        "label": "Write learned procedures",
        "detail": "After a genuinely multi-step task, saves a note to skills/.",
    },
    "memory_summaries": {
        "config": "session_summary_enabled", "default": True, "builtin": True,
        "label": "Session summaries",
        "detail": "Summarises a conversation so tomorrow's briefing can mention it.",
    },
}

# Identity and preference fields the panel may write. Everything else in
# api_keys.json is owned by a different subsystem and is not exposed.
_PREF_FIELDS = ("assistant_name", "user_name", "voice_name")


def _ok(data: Any = None, **extra: Any) -> dict:
    """Success envelope. Extra keys ride at the top level for simple callers."""
    return {"ok": True, "data": data, "error": None, **extra}


def _fail(message: str) -> dict:
    return {"ok": False, "data": None, "error": message}


# ── API keys ────────────────────────────────────────────────────────────────

def get_secrets() -> dict:
    """Status of every known credential. VALUES ARE NEVER INCLUDED."""
    audit = secrets.audit()
    return {
        "keys": [
            {
                "field": field,
                "env": info["env"],
                "set": info["set"],
                "source": info["source"],
                "label": _SECRET_LABELS.get(field, field.replace("_", " ").title()),
                "required": field == "gemini_api_key",
                "url": _SECRET_URLS.get(field, ""),
            }
            for field, info in audit.items()
        ],
        "env_path": ".env",
        "env_exists": (Path(secrets._PROJECT_ROOT) / ".env").exists(),
    }


_SECRET_LABELS = {
    "vynex_api_token": "VYNEX pairing token",
    "gemini_api_key": "Gemini API key",
    "nvidia_api_key": "NVIDIA NIM API key",
    "openrouter_api_key": "OpenRouter key",
    "tmdb_api_key": "TMDB key",
    "maptiler_api_key": "MapTiler key",
    "telegram_bot_token": "Telegram bot token",
    "home_assistant_token": "Home Assistant token",
    "json2video_api_key": "JSON2Video key",
    "opensky_client_id": "OpenSky client id",
    "opensky_client_secret": "OpenSky client secret",
}

_SECRET_URLS = {
    "gemini_api_key": "https://aistudio.google.com/app/apikey",
    "nvidia_api_key": "https://build.nvidia.com/",
    "openrouter_api_key": "https://openrouter.ai/keys",
    "tmdb_api_key": "https://www.themoviedb.org/settings/api",
    "maptiler_api_key": "https://cloud.maptiler.com/account/keys/",
    "telegram_bot_token": "https://t.me/BotFather",
    "home_assistant_token": "https://www.home-assistant.io/docs/authentication/",
    "opensky_client_id": "https://opensky-network.org/",
    "opensky_client_secret": "https://opensky-network.org/",
}


def set_secret(field: str, value: str) -> dict:
    """Write one credential to `.env`. Blank values are refused, not applied."""
    if field not in secrets.SECRET_FIELDS:
        return _fail(f"Unknown credential field: {field}")
    text = str(value or "").strip()
    if not text:
        return _fail("The value is empty — nothing was changed. "
                     "Use 'clear' to remove a credential.")
    if any(ch in text for ch in "\r\n"):
        return _fail("A credential cannot contain a line break.")
    cm._write_env_values({secrets.env_name_for(field): text})
    import os
    os.environ[secrets.env_name_for(field)] = text
    # Verify it actually landed rather than reporting success on intent.
    if not secrets.has(field):
        return _fail("The value could not be written to .env. Check file permissions.")
    return _ok({"field": field, "set": True, "written": True})


def clear_secret(field: str) -> dict:
    """Blank one credential in `.env` (an explicit, separate action)."""
    if field not in secrets.SECRET_FIELDS:
        return _fail(f"Unknown credential field: {field}")
    cm._write_env_values({secrets.env_name_for(field): ""})
    return _ok({"field": field, "set": False})


def move_legacy_secrets() -> dict:
    """Copy any secrets still in config/api_keys.json into .env and clear them."""
    legacy = {}
    for field in secrets.SECRET_FIELDS:
        value = cm.load_api_keys().get(field)
        if isinstance(value, str) and value.strip():
            legacy[field] = value.strip()
    if not legacy:
        return _ok({"moved": 0})
    cm._write_env_values({secrets.env_name_for(f): v for f, v in legacy.items()})
    removed = secrets.clear_legacy_secrets()
    return _ok({"moved": len(removed), "fields": removed})


# ── Preferences ─────────────────────────────────────────────────────────────

def _read_prefs() -> dict:
    cfg = cm.load_api_keys()
    return {
        "assistant_name": cm.get_assistant_name(),
        "user_name": cm.get_user_name(),
        "voice_name": cm.get_voice(),
        "voice_options": list(cm.AVAILABLE_VOICES),
        "input_device": cm.get_input_device(),
        "output_device": cm.get_output_device(),
        "noise_gate": {
            "enabled": cm.get_noise_gate_enabled(),
            "level": cm.get_noise_gate_level(),
        },
        "always_listening": cm.get_always_listening(),
        "lanes": {
            "camera_index": cfg.get("camera_index", 0),
            "os_system": cfg.get("os_system", ""),
        },
    }


def save_prefs(payload: dict) -> dict:
    """Save identity / voice / noise-gate settings. Only known fields are read."""
    changed: list[str] = []

    if "assistant_name" in payload or "user_name" in payload:
        cm.save_assistant_config(
            str(payload.get("assistant_name", cm.get_assistant_name())),
            str(payload.get("user_name", cm.get_user_name())),
        )
        changed.append("identity")

    voice = payload.get("voice_name")
    if isinstance(voice, str) and voice.strip():
        if voice.strip() not in cm.AVAILABLE_VOICES:
            return _fail(f"Unknown voice: {voice}. "
                         f"Choose one of {', '.join(cm.AVAILABLE_VOICES)}.")
        before = cm.get_voice()
        cm.save_voice(voice.strip())
        if cm.get_voice() != before:
            changed.append("voice")          # main.py reconnects on this

    noise = payload.get("noise_gate")
    if isinstance(noise, dict):
        if "enabled" in noise:
            cm.save_noise_gate_enabled(bool(noise["enabled"]))
            changed.append("noise_gate")
        if "level" in noise:
            cm.save_noise_gate_level(noise["level"])
            changed.append("noise_gate_level")

    if "always_listening" in payload:
        cm.save_always_listening(bool(payload["always_listening"]))
        changed.append("always_listening")

    # Device choice was listed as accepted but never actually written: it went
    # into the "ignored" set, so choosing a microphone in the Settings panel
    # returned ok:True and silently kept the old device. That is why picking a
    # headset seemed to do nothing - the app opened whatever it had before.
    if "input_device" in payload:
        new_in = str(payload.get("input_device") or "").strip()
        if new_in != cm.get_input_device():
            cm.save_input_device(new_in)
            changed.append("input_device")
    if "output_device" in payload:
        new_out = str(payload.get("output_device") or "").strip()
        if new_out != cm.get_output_device():
            cm.save_output_device(new_out)
            changed.append("output_device")

    unknown = set(payload) - set(_PREF_FIELDS) - {
        "input_device", "output_device", "noise_gate", "always_listening",
    }
    return _ok({"changed": changed, "ignored": sorted(unknown), "prefs": _read_prefs()})


# ── Plugins ─────────────────────────────────────────────────────────────────

def _plugin_dir() -> Path:
    return Path(cm.BASE_DIR) / "plugins"


def list_plugins() -> dict:
    """Every plugin file on disk, whether enabled, and whether it loads.

    Reads the LEDGER for the advertised status and the FILE SYSTEM for presence,
    so "shown as working but missing on disk" is visible instead of implied.
    """
    ledger = capability_registry.cached()
    status_by_name = {c.name: c.to_dict() for c in ledger.plugins()}
    folder = _plugin_dir()
    files = {p.stem for p in folder.glob("*.py") if not p.name.startswith("_")}

    rows = []
    for name in sorted(files | set(status_by_name)):
        cap = status_by_name.get(name, {})
        rows.append({
            "name": name,
            "file_exists": name in files,
            "enabled": cm.get_plugin_enabled(name),
            "status": cap.get("status", "Unlisted"),
            "notes": cap.get("notes", ""),
            "id": cap.get("id", ""),
        })
    return {
        "plugins": rows,
        "total": len(rows),
        "enabled": sum(1 for r in rows if r["enabled"]),
        "missing": [r["name"] for r in rows if not r["file_exists"]],
    }


def set_plugin(name: str, enabled: bool) -> dict:
    from core.plugin_loader import _NAME_RE
    if not _NAME_RE.match(str(name or "")):
        return _fail(f"Invalid plugin name: {name!r}")
    cm.save_plugin_enabled(str(name), bool(enabled))
    return _ok({"name": name, "enabled": cm.get_plugin_enabled(str(name))})


# ── Permissions ─────────────────────────────────────────────────────────────

def _known_tool_names() -> list[str]:
    """Every tool the dispatcher can route: core declarations + loaded plugins.

    Without this the permissions table is empty on a fresh install. That is not
    cosmetic: with no rows, every tool exists only as `profile_for()`'s silent
    default and the user has no way to raise one to `confirm` or `deny`, so the
    panel would advertise a control it could not actually give them.
    """
    names: set[str] = set()
    try:
        from core.tool_declarations import TOOL_DECLARATIONS
        names.update(str(item.get("name")) for item in TOOL_DECLARATIONS
                     if isinstance(item, dict) and item.get("name"))
    except Exception:
        pass
    try:
        from core.plugin_loader import discover_plugins
        registry = discover_plugins()
        names.update(str(item.get("name")) for item in (registry.list_for_ui() or [])
                     if isinstance(item, dict) and item.get("name"))
    except Exception:
        pass
    return sorted(n for n in names if n)


def get_permissions(known_tools: list[str] | None = None) -> dict:
    """The live profile table plus the built-in floor the model cannot change."""
    current = tool_permissions.all_profiles()
    tools = sorted(set(current["tools"]) | set(known_tools or []) | set(_known_tool_names()))
    return {
        "default": current["default"],
        "profiles": {name: tool_permissions.profile_for(name) for name in tools},
        "always_confirm": sorted(tool_permissions.ALWAYS_CONFIRM),
        "choices": ["auto", "confirm", "deny"],
        "total": len(tools),
    }


def set_permission(tool: str, profile: str) -> dict:
    """Set one tool's profile. The built-in floor cannot be lowered."""
    tool_name = str(tool or "").strip()
    choice = str(profile or "").strip().lower()
    if not tool_name:
        return _fail("No tool name given.")
    if choice not in ("auto", "confirm", "deny"):
        return _fail(f"Profile must be auto, confirm or deny — not {profile!r}.")
    if tool_name in tool_permissions.ALWAYS_CONFIRM and choice != "confirm":
        return _fail(
            f"'{tool_name}' is always confirm-gated: it is irreversible and the "
            "gate cannot be lowered from the UI. This is deliberate."
        )

    cfg = cm.load_api_keys()
    table = cfg.get("tool_permissions")
    table = dict(table) if isinstance(table, dict) else {}
    table[tool_name] = choice
    cm._patch_config(tool_permissions=table)
    # Re-arm the live table so the next tool call sees the change.
    tool_permissions.load_from_config(cm.load_api_keys())
    return _ok({"tool": tool_name, "profile": tool_permissions.profile_for(tool_name)})


def set_default_permission(profile: str) -> dict:
    choice = str(profile or "").strip().lower()
    if choice not in ("auto", "confirm", "deny"):
        return _fail(f"Default must be auto, confirm or deny — not {profile!r}.")
    cm._patch_config(tool_permission_default=choice)
    tool_permissions.load_from_config(cm.load_api_keys())
    return _ok({"default": tool_permissions.all_profiles()["default"]})


# ── Autonomy ────────────────────────────────────────────────────────────────

def get_autonomy() -> dict:
    cfg = cm.load_api_keys()
    rows = []
    for key, spec in AUTONOMY.items():
        value = cfg.get(spec["config"], spec["default"])
        rows.append({
            "key": key,
            "config": spec["config"],
            "label": spec["label"],
            "detail": spec["detail"],
            "enabled": value if isinstance(value, bool) else spec["default"],
            "default": spec["default"],
        })
    return {"behaviours": rows}


def set_autonomy(key: str, enabled: bool) -> dict:
    spec = AUTONOMY.get(str(key))
    if not spec:
        return _fail(f"Unknown autonomous behaviour: {key}")
    if spec["builtin"] is False and key == "autostart_boot":
        # Startup is owned by core.autostart, which knows how to register and
        # unregister with the OS; a raw config write would only lie about it.
        try:
            from core import autostart
            result = autostart.set_enabled(bool(enabled))
        except Exception as exc:
            return _fail(f"Could not change startup registration: {exc}")
        cm._patch_config(**{spec["config"]: bool(result.enabled)})
        return _ok({"key": key, "enabled": bool(result.enabled),
                    "message": getattr(result, "message", "")})
    cm._patch_config(**{spec["config"]: bool(enabled)})
    # The HUD's switch re-renders from this value, so the resulting state is
    # echoed at the envelope's top level as well as inside `data`: a caller can
    # read `reply["enabled"]` without knowing the shape of a successful save.
    return _ok({"key": key, "enabled": bool(enabled)}, enabled=bool(enabled))


# ── Capability ledger ───────────────────────────────────────────────────────

def get_capabilities(refresh: bool = False) -> dict:
    if refresh:
        capability_registry.invalidate()
    return capability_registry.cached().as_payload()


# ── Ollama provider ─────────────────────────────────────────────────────────

def get_ollama() -> dict:
    """Discover existing Ollama models and the currently selected default."""
    try:
        from core.secrets import load_env
        load_env()
    except Exception:
        pass

    import os
    from intelligence.ollama import tags

    base_url = str(os.environ.get("OLLAMA_BASE_URL") or
                   "http://127.0.0.1:11434").strip().rstrip("/")
    selected = str(os.environ.get("OLLAMA_MODEL") or "").strip()
    status = tags(base_url)
    names = [str(row["name"]) for row in status.get("models", [])]
    if selected not in names and names:
        selected = names[0]
    elif not names:
        selected = ""
    return {
        "base_url": base_url,
        "selected": selected,
        "connected": bool(status["ok"]),
        "error": status.get("error") or "",
        "latency_s": status.get("latency_s", 0),
        "models": status.get("models", []),
    }


def test_ollama(payload: dict | None = None) -> dict:
    """Test the server and send one real conversation turn to the selected model."""
    data = payload if isinstance(payload, dict) else {}
    import os
    from intelligence.ollama import normalise_url, test_chat

    base_url = str(data.get("base_url") or os.environ.get("OLLAMA_BASE_URL")
                   or "http://127.0.0.1:11434").strip()
    model = str(data.get("model") or os.environ.get("OLLAMA_MODEL") or "").strip()
    if not model:
        from intelligence.ollama import tags
        listed = tags(normalise_url(base_url))
        if listed.get("models"):
            model = str(listed["models"][0]["name"])
    if not model:
        return _fail("Ollama is reachable but no installed model was found.")
    result = test_chat(normalise_url(base_url), model)
    if not result["ok"]:
        return _fail(result["error"])
    return _ok({
        "base_url": normalise_url(base_url),
        "model": model,
        "reply": result["reply"],
        "latency_s": result["latency_s"],
        "prompt_tokens": result["prompt_tokens"],
        "completion_tokens": result["completion_tokens"],
    })


def set_ollama(payload: dict | None = None) -> dict:
    """Persist the selected Ollama URL/model in .env without installing models."""
    data = payload if isinstance(payload, dict) else {}
    base_url = str(data.get("base_url") or "").strip()
    model = str(data.get("model") or "").strip()
    if base_url and (not base_url.startswith(("http://", "https://"))
                     or any(ch.isspace() for ch in base_url)):
        return _fail("Ollama URL must be an HTTP or HTTPS base URL.")
    if any(ch in model for ch in "\r\n") or any(ch in base_url for ch in "\r\n"):
        return _fail("Ollama settings cannot contain line breaks.")

    values = {}
    if base_url:
        values["OLLAMA_BASE_URL"] = base_url.rstrip("/")
    if model:
        values["OLLAMA_MODEL"] = model
    if not values:
        return _fail("Choose a base URL or installed model.")
    cm._write_env_values(values)
    import os
    os.environ.update(values)
    if model:
        saved = cm.load_api_keys().get("ai_routing_preferences")
        saved = dict(saved) if isinstance(saved, dict) else {}
        saved["ollama_model"] = model
        cm._patch_config(ai_routing_preferences=saved)
    return _ok({"base_url": os.environ.get("OLLAMA_BASE_URL", ""),
                "selected": os.environ.get("OLLAMA_MODEL", ""),
                "written": True})


def get_ai_routing() -> dict:
    cfg = cm.load_api_keys()
    saved = cfg.get("ai_routing_preferences")
    saved = saved if isinstance(saved, dict) else {}
    mode = str(saved.get("mode") or "automatic")
    if mode not in ("automatic", "ollama", "gemini", "nvidia"):
        mode = "automatic"
    gemini_model = str(saved.get("gemini_model") or "").strip()
    nvidia_model = str(saved.get("nvidia_model") or "").strip()
    openai_model = str(saved.get("openai_model") or "").strip()
    anthropic_model = str(saved.get("anthropic_model") or "").strip()
    ollama_model = str(saved.get("ollama_model") or "").strip()
    try:
        from intelligence.config import load_settings
        providers = load_settings().by_id()
        gemini = providers.get("gemini")
        nvidia = providers.get("nvidia")
        openai = providers.get("openai")
        anthropic = providers.get("anthropic")
        gemini_configured = bool(gemini and gemini.configured)
        nvidia_configured = bool(nvidia and nvidia.configured)
        openai_configured = bool(openai and openai.configured)
        anthropic_configured = bool(anthropic and anthropic.configured)
        if not gemini_model and gemini:
            gemini_model = str(gemini.default_model_hint or "")
        if not nvidia_model and nvidia:
            nvidia_model = str(nvidia.default_model_hint or "")
        if not openai_model and openai:
            openai_model = str(openai.default_model_hint or "")
        if not anthropic_model and anthropic:
            anthropic_model = str(anthropic.default_model_hint or "")
    except Exception:
        gemini_configured = bool(secrets.has("gemini_api_key"))
        nvidia_configured = bool(secrets.has("nvidia_api_key"))
        openai_configured = bool(secrets.has("openai_api_key"))
        anthropic_configured = bool(secrets.has("anthropic_api_key"))
    local = get_ollama()
    return {
        "mode": mode,
        "gemini_model": gemini_model,
        "nvidia_model": nvidia_model,
        "openai_model": openai_model,
        "anthropic_model": anthropic_model,
        "ollama_model": ollama_model or local.get("selected", ""),
        "gemini_configured": gemini_configured,
        "nvidia_configured": nvidia_configured,
        "openai_configured": openai_configured,
        "anthropic_configured": anthropic_configured,
        "ollama_connected": bool(local.get("connected")),
        "ollama_url": local.get("base_url", "http://127.0.0.1:11434"),
        "ollama_selected": local.get("selected", ""),
        "ollama_error": local.get("error", ""),
        "ollama_latency_s": local.get("latency_s", 0),
        "ollama_models": local.get("models", []),
    }


def get_ai_routing_preferences() -> dict:
    """Read saved model preferences without probing network or local services."""
    saved = cm.load_api_keys().get("ai_routing_preferences")
    saved = saved if isinstance(saved, dict) else {}
    mode = str(saved.get("mode") or "automatic")
    if mode not in ("automatic", "ollama", "gemini", "nvidia"):
        mode = "automatic"
    return {"mode": mode, **{
        key: str(saved.get(key) or "").strip()
        for key in ("gemini_model", "nvidia_model", "openai_model",
                    "anthropic_model", "ollama_model")
    }}


def set_ai_routing(payload: dict | None = None) -> dict:
    data = payload if isinstance(payload, dict) else {}
    mode = str(data.get("mode") or "").strip().lower()
    if mode not in ("automatic", "ollama", "gemini", "nvidia"):
        return _fail("Choose automatic, Ollama, Gemini or NVIDIA routing.")
    if mode == "nvidia" and not secrets.has("nvidia_api_key"):
        return _fail("Save an NVIDIA API key before activating NVIDIA routing.")
    gemini_model = str(data.get("gemini_model") or "").strip()
    nvidia_model = str(data.get("nvidia_model") or "").strip()
    openai_model = str(data.get("openai_model") or "").strip()
    anthropic_model = str(data.get("anthropic_model") or "").strip()
    ollama_model = str(data.get("ollama_model") or "").strip()
    model_names = gemini_model + nvidia_model + openai_model + anthropic_model + ollama_model
    if any(ch in model_names for ch in "\r\n"):
        return _fail("Model names cannot contain line breaks.")
    if max(map(len, (gemini_model, nvidia_model, openai_model,
                     anthropic_model, ollama_model))) > 160:
        return _fail("Model names must be 160 characters or fewer.")
    if ollama_model:
        local = get_ollama()
        installed = {str(item.get("name") or "")
                     for item in local.get("models", [])}
        if local.get("connected") and ollama_model not in installed:
            return _fail("Select an installed Ollama model; JARVIS will not download models.")
    prefs = {"mode": mode, "gemini_model": gemini_model,
             "nvidia_model": nvidia_model,
             "openai_model": openai_model,
             "anthropic_model": anthropic_model,
             "ollama_model": ollama_model}
    cm._patch_config(ai_routing_preferences=prefs)
    return _ok(prefs)


def test_gemini(payload: dict | None = None) -> dict:
    data = payload if isinstance(payload, dict) else {}
    try:
        from intelligence.config import load_settings
        provider = load_settings().by_id().get("gemini")
        if provider is None or not provider.configured:
            return _fail("Gemini is not configured. Add a Gemini API key in Settings → Secrets.")
        provider.timeout = 8.0
        model = str(data.get("model") or "").strip()
        health = provider.health(refresh=True)
        if not health.ok:
            return _fail(health.detail)
        if not model:
            model = (provider.default_model_hint
                     or next(iter(provider._pick_discovered(health.models)), ""))
        if not model:
            return _fail("Gemini is reachable but no text-generation model was listed.")
        from intelligence.types import ChatRequest, Message
        result = provider.complete(ChatRequest(
            messages=(Message("user", "Reply with OK."),), max_tokens=8), model)
        return _ok({"connected": True, "model": model,
                    "models": list(health.models),
                    "latency_s": result.latency_s})
    except Exception as exc:
        return _fail(f"Gemini test failed: {exc}")


def test_nvidia(payload: dict | None = None) -> dict:
    data = payload if isinstance(payload, dict) else {}
    try:
        from intelligence.config import load_settings
        provider = load_settings().by_id().get("nvidia")
        if provider is None or not provider.configured:
            return _fail("NVIDIA NIM is not configured. Add its API key in Settings → API Secrets.")
        provider.timeout = 12.0
        model = str(data.get("model") or provider.default_model_hint or "").strip()
        if not model:
            return _fail("Choose an NVIDIA NIM model in AI provider settings.")
        from intelligence.types import ChatRequest, Message
        result = provider.complete(ChatRequest(
            messages=(Message("user", "Reply with OK."),), max_tokens=8), model)
        return _ok({"connected": True, "model": model,
                    "latency_s": result.latency_s})
    except Exception as exc:
        return _fail(f"NVIDIA NIM test failed: {exc}")


def _test_openai_compatible(provider_id: str, label: str,
                            payload: dict | None = None) -> dict:
    data = payload if isinstance(payload, dict) else {}
    try:
        from intelligence.config import load_settings
        provider = load_settings().by_id().get(provider_id)
        if provider is None or not provider.configured:
            return _fail(f"{label} is not configured. Add its API key in Settings → API Secrets.")
        model = str(data.get("model") or provider.default_model_hint or "").strip()
        if not model:
            return _fail(f"Enter a {label} model in AI provider settings first.")
        provider.timeout = 12.0
        from intelligence.types import ChatRequest, Message
        result = provider.complete(ChatRequest(
            messages=(Message("user", "Reply with OK."),), max_tokens=8), model)
        return _ok({"connected": True, "model": model,
                    "latency_s": result.latency_s})
    except Exception as exc:
        return _fail(f"{label} test failed: {exc}")


def test_openai(payload: dict | None = None) -> dict:
    return _test_openai_compatible("openai", "OpenAI", payload)


def test_anthropic(payload: dict | None = None) -> dict:
    return _test_openai_compatible("anthropic", "Anthropic", payload)


def get_desktop_preferences() -> dict:
    cfg = cm.load_api_keys()
    saved = cfg.get("desktop_preferences")
    saved = saved if isinstance(saved, dict) else {}
    close_behavior = str(saved.get("close_behavior") or "companion")
    if close_behavior not in ("companion", "tray"):
        close_behavior = "companion"
    return {
        "reduced_motion": bool(saved.get("reduced_motion", False)),
        "animations_paused": bool(saved.get("animations_paused", False)),
        "close_behavior": close_behavior,
    }


def set_desktop_preferences(payload: dict | None = None) -> dict:
    data = payload if isinstance(payload, dict) else {}
    current = cm.load_api_keys().get("desktop_preferences")
    preferences = dict(current) if isinstance(current, dict) else {}
    if "reduced_motion" in data:
        if not isinstance(data["reduced_motion"], bool):
            return _fail("Reduced motion must be a boolean.")
        preferences["reduced_motion"] = data["reduced_motion"]
    if "animations_paused" in data:
        if not isinstance(data["animations_paused"], bool):
            return _fail("Animation pause must be a boolean.")
        preferences["animations_paused"] = data["animations_paused"]
    if "close_behavior" in data:
        close_behavior = str(data["close_behavior"] or "")
        if close_behavior not in ("companion", "tray"):
            return _fail("Close behavior must be companion or tray.")
        preferences["close_behavior"] = close_behavior
    cm._patch_config(desktop_preferences=preferences)
    return _ok(get_desktop_preferences())


# ── Overview ────────────────────────────────────────────────────────────────

def overview() -> dict:
    """Everything the Settings panel needs on open, in one round trip."""
    ledger = capability_registry.cached()
    plugins = list_plugins()
    return {
        "profile": _read_prefs(),
        "secrets": get_secrets(),
        "plugins": plugins,
        "permissions": get_permissions(),
        "autonomy": get_autonomy(),
        "capabilities": ledger.as_payload(),
        "health": {
            "gemini_key": secrets.has("gemini_api_key"),
            "plugins_loaded": plugins["enabled"],
            "plugins_total": plugins["total"],
            "plugins_missing": plugins["missing"],
            "capabilities_total": ledger.summary()["total"],
            "capabilities_working": ledger.summary()["working"],
            "ledger_problems": ledger.problems,
        },
    }


# ── Dispatch ────────────────────────────────────────────────────────────────

def handle(command: str, payload: dict | None = None) -> dict:
    """The single entry point the bridge calls. Always returns the envelope."""
    data = payload if isinstance(payload, dict) else {}
    cmd = str(command or "").strip()
    try:
        handler = _COMMANDS.get(cmd)
        if handler is None:
            return _fail(f"Unknown settings command: {cmd!r}")
        return handler(data)
    except Exception as exc:                       # never cross the Qt thread
        import logging
        logging.getLogger(__name__).exception("Settings command %s failed", cmd)
        return _fail(f"{cmd} failed: {exc}")


def _dispatch_table() -> dict[str, Callable[[dict], dict]]:
    return {
        "overview":         lambda d: _ok(overview()),
        "getSecrets":       lambda d: _ok(get_secrets()),
        "setSecret":        lambda d: set_secret(d.get("field", ""), d.get("value", "")),
        "clearSecret":      lambda d: clear_secret(d.get("field", "")),
        "moveLegacy":       lambda d: move_legacy_secrets(),
        "getPrefs":         lambda d: _ok(_read_prefs()),
        "savePrefs":        lambda d: save_prefs(d),
        "listPlugins":      lambda d: _ok(list_plugins()),
        "setPlugin":        lambda d: set_plugin(d.get("name", ""), bool(d.get("enabled"))),
        "getPermissions":   lambda d: _ok(get_permissions(d.get("tools"))),
        "setPermission":    lambda d: set_permission(d.get("tool", ""), d.get("profile", "")),
        "setDefaultPermission": lambda d: set_default_permission(d.get("profile", "")),
        "getAutonomy":      lambda d: _ok(get_autonomy()),
        "setAutonomy":      lambda d: set_autonomy(d.get("key", ""), bool(d.get("enabled"))),
        "getCapabilities":  lambda d: _ok(get_capabilities(bool(d.get("refresh")))),
        "getOllama":        lambda d: _ok(get_ollama()),
        "testOllama":       lambda d: test_ollama(d),
        "setOllama":        lambda d: set_ollama(d),
        "getAIRouting":    lambda d: _ok(get_ai_routing()),
        "getAIRoutingPreferences": lambda d: _ok(get_ai_routing_preferences()),
        "setAIRouting":    lambda d: set_ai_routing(d),
        "testGemini":      lambda d: test_gemini(d),
        "testNvidia":      lambda d: test_nvidia(d),
        "testOpenAI":      lambda d: test_openai(d),
        "testAnthropic":   lambda d: test_anthropic(d),
        "refreshLocalModels": lambda d: _ok(get_ollama()),
        "getDesktop":      lambda d: _ok(get_desktop_preferences()),
        "setDesktop":      lambda d: set_desktop_preferences(d),
        "getVynex":        lambda d: _ok(_get_vynex()),
        "saveVynex":       lambda d: _save_vynex(d),
    }


def _get_vynex() -> dict:
    from memory import config_manager
    from core import secrets
    cfg = config_manager.load_api_keys()
    return {"base_url": cfg.get("vynex_base_url") or "http://127.0.0.1:47831/v1",
            "token_set": secrets.has("vynex_api_token"),
            "executable": cfg.get("vynex_executable") or "",
            "music_player": "spotify" if str(cfg.get("music_player") or "vynex").lower() == "spotify" else "vynex"}


def _save_vynex(data: dict) -> dict:
    import urllib.parse
    base = str(data.get("base_url") or "http://127.0.0.1:47831/v1").strip().rstrip("/")
    parsed = urllib.parse.urlsplit(base)
    if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
        return _fail("VYNEX must use an HTTP localhost address.")
    token = str(data.get("token") or "").strip()
    executable = str(data.get("executable") or "").strip()
    music_player = str(data.get("music_player") or "vynex").strip().lower()
    if music_player not in {"vynex", "spotify"}:
        return _fail("Choose VYNEX or Spotify as the music player.")
    if len(token) > 512 or any(c in token for c in "\r\n"):
        return _fail("The VYNEX token is invalid.")
    from memory import config_manager
    from core import secrets
    config_manager._patch_config(vynex_base_url=base, vynex_executable=executable[:1024],
                                 music_player=music_player)
    if token:
        config_manager._write_env_values({secrets.env_name_for("vynex_api_token"): token})
        if not secrets.has("vynex_api_token"):
            return _fail("Could not store the VYNEX pairing token in the local secrets file.")
    return _ok(_get_vynex())


_COMMANDS = _dispatch_table()
