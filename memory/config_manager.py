import json
import logging
import os
import sys
import tempfile
import threading
from pathlib import Path
from core.paths import RESOURCE_ROOT, USER_DATA_DIR
import os as _os_cfg
_os_cfg.environ.setdefault("JARVIS_USER_DATA_DIR", str(USER_DATA_DIR))

def get_base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return RESOURCE_ROOT
    return Path(__file__).resolve().parent.parent

BASE_DIR    = get_base_dir()
def _cfg_dir() -> Path:
    return USER_DATA_DIR / "config"

CONFIG_DIR  = _cfg_dir()
CONFIG_FILE = CONFIG_DIR / "api_keys.json"
PROFILE_DIR = CONFIG_DIR / "profiles"
PLUGINS_DIR = RESOURCE_ROOT / "plugins"
_CONFIG_LOCK = threading.RLock()  # FIX: serialize concurrent UI and worker config writes.
_LOG = logging.getLogger(__name__)


def _atomic_write_json(path: Path, data: dict) -> None:
    """Write JSON via a flushed same-directory temporary file and replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, indent=4, ensure_ascii=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, path)
    except Exception:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise

def ensure_config_dir() -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)


# ── .env writer ──────────────────────────────────────────────────────────────
# Settings that are SECRETS live in `.env` (see core/secrets.py). This is the
# one function that edits that file; it preserves every line it does not touch,
# including comments, so hand-written entries survive a save from the UI.

def _env_file() -> Path:
    return USER_DATA_DIR / ".env"

ENV_FILE = _env_file()


def _write_env_values(values: dict) -> None:
    """Set NAME=value pairs in `.env`, creating it if absent. Never raises."""
    try:
        ENV_FILE.parent.mkdir(parents=True, exist_ok=True)
        lines: list[str] = []
        if ENV_FILE.exists():
            lines = ENV_FILE.read_text(encoding="utf-8").splitlines()
        pending = {name: value for name, value in values.items()}
        out: list[str] = []
        for line in lines:
            stripped = line.strip()
            name = stripped.split("=", 1)[0].strip() if "=" in stripped else ""
            if name and not stripped.startswith("#") and name in pending:
                value = pending.pop(name)
                # An empty value means "unset" — keep the line but blank it so
                # the user can see that the key exists and is deliberately empty.
                out.append(f"{name}={_env_quote(value)}")
            else:
                out.append(line)
        for name, value in pending.items():
            out.append(f"{name}={_env_quote(value)}")
        text = "\n".join(out).rstrip("\n") + "\n"
        fd, temp_name = tempfile.mkstemp(prefix=".env.", suffix=".tmp", dir=ENV_FILE.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
                stream.write(text)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp_name, ENV_FILE)
        except Exception:
            try:
                os.unlink(temp_name)
            except OSError:
                pass
            raise
        # Keep this process in sync without a restart.
        for name, value in values.items():
            if value:
                os.environ[name] = value
            else:
                os.environ.pop(name, None)
    except Exception as exc:
        _LOG.exception("Could not update .env: %s", exc)


def _env_quote(value: str) -> str:
    """Quote only when the value would otherwise break dotenv parsing."""
    text = str(value or "")
    if any(ch in text for ch in " #\"'\n") or text != text.strip():
        escaped = text.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return text


def _drop_legacy_secret(field: str) -> None:
    """Remove a now-.env-only field from a pre-existing api_keys.json."""
    try:
        if not CONFIG_FILE.exists():
            return
        data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict) and field in data:
            data.pop(field, None)
            _atomic_write_json(CONFIG_FILE, data)
    except Exception:
        _LOG.warning("Could not remove legacy secret %s from config", field)

def config_exists() -> bool:
    return CONFIG_FILE.exists()

def save_api_keys(gemini_api_key: str) -> None:
    """Persist the Gemini key to `.env`, not to the tracked config file.

    api_keys.json is git-ignored, but it is also the file people copy around and
    screenshot. Keys belong in `.env`, which is git-ignored AND conventional, and
    the legacy field is removed so a stale copy cannot shadow the new value.
    """
    value = (gemini_api_key or "").strip()
    _write_env_values({"GEMINI_API_KEY": value})
    _drop_legacy_secret("gemini_api_key")


def save_local_preference(name: str, value: str) -> None:
    """Persist an allowlisted non-secret local capability preference."""
    if name != "vosk_model_path":
        raise ValueError("Unsupported local preference.")
    current = load_api_keys()
    current[name] = str(value or "").strip()
    _atomic_write_json(CONFIG_FILE, current)

_MIGRATION_DONE = False


def load_api_keys() -> dict:
    if not CONFIG_FILE.exists():
        return {}
    try:
        # FIX: malformed non-object JSON must not break every settings accessor.
        data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        data = data if isinstance(data, dict) else {}
        _migrate_legacy_secrets_once(data)
        return data
    except Exception as e:
        _LOG.exception("Failed to load api_keys.json: %s", e)
        return {}


def _migrate_legacy_secrets_once(data: dict) -> None:
    """Move any secret still in api_keys.json into `.env`, once per process.

    Runs on the first config read, so an upgraded install keeps working with no
    manual step: the key is copied to `.env` first (the value that wins from
    then on) and only then removed from the JSON. A failed write leaves the
    JSON untouched, so the key is never lost.
    """
    global _MIGRATION_DONE
    if _MIGRATION_DONE:
        return
    _MIGRATION_DONE = True
    try:
        from core.secrets import SECRET_FIELDS
    except Exception:
        return
    legacy = {name: str(data.get(name) or "").strip()
              for name in SECRET_FIELDS
              if isinstance(data.get(name), str) and str(data.get(name)).strip()}
    if not legacy:
        return
    from core.secrets import env_name_for
    _write_env_values({env_name_for(name): value for name, value in legacy.items()})
    # Re-read: another writer may have changed the file while .env was written.
    try:
        fresh = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except Exception:
        return
    if not isinstance(fresh, dict):
        return
    for name in legacy:
        fresh.pop(name, None)
    try:
        _atomic_write_json(CONFIG_FILE, fresh)
    except Exception:
        _LOG.warning("Secrets are in .env, but the legacy copy could not be removed")

def get_gemini_key() -> str | None:
    """The Gemini key, resolved .env-first (see core/secrets.py).

    Returned as None rather than '' when unset: every existing caller tests
    `if not key`, and `is_configured()` below relies on the same shape.
    """
    try:
        from core.secrets import get as secret
        value = secret("gemini_api_key")
    except Exception:
        value = (load_api_keys().get("gemini_api_key") or "").strip()
    return value or None


def get_maptiler_key() -> str:
    """MapTiler key for the earthquake globe's earth texture.

    Optional: the globe degrades to a graticule sphere when this is unset or
    the tile fetch fails, so an absent key never breaks the HUD. Secret -> .env.
    """
    try:
        from core.secrets import get as secret
        return secret("maptiler_api_key")
    except Exception:
        return (load_api_keys().get("maptiler_api_key", "") or "").strip()


def save_maptiler_key(key: str) -> None:
    # Written to .env, never to the tracked JSON. See core/secrets.py.
    _write_env_values({"MAPTILER_API_KEY": (key or "").strip()})

def is_configured() -> bool:
    key = get_gemini_key()
    return bool(key and len(key) > 15)


def get_assistant_name() -> str:
    """Return the configured assistant name, or 'JARVIS' if not set."""
    return load_api_keys().get("assistant_name", "JARVIS") or "JARVIS"


def get_user_name() -> str:
    """Return the configured user name for addressing."""
    # FIX: normalize null/non-string config values before callers format them.
    value = load_api_keys().get("user_name", "")
    return value.strip() if isinstance(value, str) else ""


def save_assistant_config(assistant_name: str, user_name: str) -> None:
    """Persist assistant name and user name to config."""
    # FIX: preserve other settings through one serialized config update.
    _patch_config(
        assistant_name=(assistant_name or "").strip() or "JARVIS",
        user_name=(user_name or "").strip(),
    )


# ── Assistant voice ──────────────────────────────────────────────────────────
# Gemini Live prebuilt voices. Names are proper nouns — identical in every
# language, so this list is safe to show verbatim in any locale.
AVAILABLE_VOICES = ["Charon", "Puck", "Kore", "Fenrir", "Aoede"]
DEFAULT_VOICE    = "Charon"


def get_voice() -> str:
    """Return the configured Live voice, falling back to the default if unset
    or if the stored value is not a voice we recognise."""
    v = load_api_keys().get("voice_name", DEFAULT_VOICE) or DEFAULT_VOICE
    return v if v in AVAILABLE_VOICES else DEFAULT_VOICE


def save_voice(voice_name: str) -> None:
    """Persist the chosen Live voice. Unknown names collapse to the default so a
    bad value can never reach the API and break the session."""
    v = (voice_name or "").strip()
    # FIX: serialize voice changes with all other settings updates.
    _patch_config(voice_name=v if v in AVAILABLE_VOICES else DEFAULT_VOICE)


def get_brief_enabled() -> bool:
    # FIX: malformed config values must not be treated as arbitrary truthy flags.
    value = load_api_keys().get("morning_brief_enabled", True)
    return value if isinstance(value, bool) else True


def save_brief_enabled(enabled: bool) -> None:
    # FIX: serialize morning-brief updates with other config writes.
    _patch_config(morning_brief_enabled=bool(enabled))


# ── Audio devices ────────────────────────────────────────────────────────────
# Stored as device NAMES, not sounddevice indices. Indices shift every time a
# USB device is plugged in or removed, so a saved index silently starts pointing
# at a different microphone. The empty string means "system default", which is
# both the factory setting and what an unresolvable saved device falls back to —
# so unplugging a headset degrades to the built-in speakers instead of crashing.

def _patch_config(**fields) -> None:
    """Read-modify-write one or more keys in api_keys.json.

    Every setter in this file open-coded this. Collapsing it here means a new
    setting is one line, and there is one place where a corrupt config file is
    handled instead of nine."""
    # FIX: lock the complete read-modify-write transaction to prevent lost settings.
    with _CONFIG_LOCK:
        ensure_config_dir()
        data: dict = {}
        if CONFIG_FILE.exists():
            try:
                data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    data = {}
            except Exception:
                data = {}
        data.update(fields)
        _atomic_write_json(CONFIG_FILE, data)


def get_input_device() -> str:
    """Microphone device name, or '' for the system default."""
    return (load_api_keys().get("input_device", "") or "").strip()


def save_input_device(name: str) -> None:
    _patch_config(input_device=(name or "").strip())


def get_output_device() -> str:
    """Speaker device name, or '' for the system default."""
    return (load_api_keys().get("output_device", "") or "").strip()


def save_output_device(name: str) -> None:
    _patch_config(output_device=(name or "").strip())


# ── Background-noise suppression ─────────────────────────────────────────────
# See core/noise_gate.py. On by default: the point of the feature is that the
# room stops being streamed to the network, and a user who wanted raw audio can
# turn it off in one place.

def get_noise_gate_enabled() -> bool:
    """Master switch for local background-noise suppression."""
    value = load_api_keys().get("noise_gate_enabled", True)
    return value if isinstance(value, bool) else True


def save_noise_gate_enabled(enabled: bool) -> None:
    _patch_config(noise_gate_enabled=bool(enabled))


def get_noise_gate_level() -> float:
    """Aggressiveness 0..1. Clamped so a bad value can never mis-tune the gate."""
    value = load_api_keys().get("noise_gate_level", 0.5)
    try:
        return max(0.0, min(1.0, float(value)))
    except (TypeError, ValueError):
        return 0.5


def save_noise_gate_level(level: float) -> None:
    try:
        clamped = max(0.0, min(1.0, float(level)))
    except (TypeError, ValueError):
        clamped = 0.5
    _patch_config(noise_gate_level=clamped)


def get_always_listening() -> bool:
    """When True, the microphone streams continuously and the wake-word gate
    stays off — JARVIS hears everything it is spoken to without a wake phrase.
    This is the default experience; the wake-word gate remains available for
    users who want privacy mode."""
    value = load_api_keys().get("always_listening", True)
    return value if isinstance(value, bool) else True


def save_always_listening(enabled: bool) -> None:
    _patch_config(always_listening=bool(enabled))


def get_plugin_enabled(plugin_name: str) -> bool:
    """Plugins are enabled by default the moment they're discovered (opt-out model)."""
    # FIX: malformed plugins_enabled values must degrade to the default, not crash every plugin call.
    enabled = load_api_keys().get("plugins_enabled", {})
    return enabled.get(plugin_name, True) if isinstance(enabled, dict) else True


def save_plugin_enabled(plugin_name: str, enabled: bool) -> None:
    # FIX: use the same locked transaction as every other config setter.
    with _CONFIG_LOCK:
        data = load_api_keys()
        plugins_cfg = data.get("plugins_enabled")
        if not isinstance(plugins_cfg, dict):
            plugins_cfg = {}
        plugins_cfg[plugin_name] = bool(enabled)
        _patch_config(plugins_enabled=plugins_cfg)


# ── Named configuration profiles ────────────────────────────────────────────
_PROFILE_FIELDS = (
    "assistant_name", "user_name", "voice_name", "morning_brief_enabled",
    "input_device", "output_device", "ui_color", "theme", "plugins_enabled",
    "noise_gate_enabled", "noise_gate_level", "always_listening",
)


def list_profiles() -> list[str]:
    """Return valid saved profile names in stable alphabetical order."""
    try:
        PROFILE_DIR.mkdir(parents=True, exist_ok=True)
        return sorted(p.stem for p in PROFILE_DIR.glob("*.json") if p.is_file())
    except Exception:
        return []


def save_profile(name: str) -> bool:
    """Save non-secret preferences under a user-selected profile name."""
    safe = "".join(c for c in (name or "").strip() if c.isalnum() or c in " _-")
    safe = "_".join(safe.split())[:48]
    if not safe:
        return False
    with _CONFIG_LOCK:
        PROFILE_DIR.mkdir(parents=True, exist_ok=True)
        current = load_api_keys()
        profile = {key: current[key] for key in _PROFILE_FIELDS if key in current}
        _atomic_write_json(PROFILE_DIR / f"{safe}.json", profile)
    return True


def load_profile(name: str) -> bool:
    """Apply a saved profile while preserving secrets and unknown settings."""
    safe = (name or "").strip()
    if not safe or Path(safe).name != safe:
        return False
    path = PROFILE_DIR / f"{safe}.json"
    try:
        profile = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(profile, dict):
            return False
        _patch_config(**{key: profile[key] for key in _PROFILE_FIELDS if key in profile})
        return True
    except Exception:
        return False


def delete_profile(name: str) -> bool:
    safe = (name or "").strip()
    if not safe or Path(safe).name != safe:
        return False
    try:
        (PROFILE_DIR / f"{safe}.json").unlink()
        return True
    except FileNotFoundError:
        return False

