"""
core/secrets.py – one place that decides where a credential comes from.

WHY THIS EXISTS
    Credentials used to live only in `config/api_keys.json`: a plaintext file in
    the project folder that every module opened on its own. That is fine for
    convenience settings (a voice name, a device name) and wrong for anything
    that is a key, a token or a password – it is the first file anyone shares
    when they post a screenshot of the project tree, and the first file a backup
    tool copies to a cloud drive.

    NEXUS moves every SECRET to `.env` (git-ignored, read by `python-dotenv`) and
    keeps `config/api_keys.json` for preferences only. There is exactly one
    precedence rule, written here and nowhere else:

        1. a real process environment variable   (highest – lets you override)
        2. the project `.env` file
        3. the legacy value in config/api_keys.json   (lowest – migration window)

    Nothing in this module ever logs, prints, or returns a secret in an error
    message. `redact()` is provided for the rare place that must show *that* a
    key is set without showing the key.

WHAT IS *NOT* HERE
    Profiles in `config/profiles/`, `config/email_config.json` and `*.csv`
    exports (Bitwarden / 1Password) keep their own handling. The CSV exports are
    read on demand and never copied; the audit inspects them in memory only.
    See `plugins/password_audit.py`.

MIGRATION
    `scripts/migrate_secrets_to_env.py` reads the legacy JSON once, writes `.env`
    with the same values, and clears the secret fields in the JSON. Run it once
    after upgrading; re-running is a no-op when `.env` already has the value.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from core.paths import USER_DATA_DIR

# Kept as module-level paths so tests and embedding applications can redirect
# credential storage without changing process-wide environment variables.
_PROJECT_ROOT = USER_DATA_DIR
_ENV_PATH = USER_DATA_DIR / ".env"


def _project_root() -> Path:
    """Return the active user-data root (overridable by the test harness)."""
    return Path(_PROJECT_ROOT)


def _env_path() -> Path:
    """Return the active .env path (overridable by the test harness)."""
    return Path(_ENV_PATH)


# –––– The secret registry ––––
# config_key  -> environment variable name.
# A key listed here is REMOVED from config/api_keys.json by the migration and is
# never read from it again once `.env` has a value.
SECRET_FIELDS: dict[str, str] = {
    "vynex_api_token":    "VYNEX_API_TOKEN",
    "gemini_api_key":       "GEMINI_API_KEY",
    "nvidia_api_key":       "NVIDIA_API_KEY",
    "openai_api_key":       "OPENAI_API_KEY",
    "anthropic_api_key":    "ANTHROPIC_API_KEY",
    "openrouter_api_key":   "OPENROUTER_API_KEY",
    "custom_llm_api_key":   "CUSTOM_LLM_API_KEY",
    "tmdb_api_key":         "TMDB_API_KEY",
    "maptiler_api_key":     "MAPTILER_API_KEY",
    "telegram_bot_token":   "TELEGRAM_BOT_TOKEN",
    "home_assistant_token": "HOME_ASSISTANT_TOKEN",
    "json2video_api_key":   "JSON2VIDEO_API_KEY",
    "opensky_client_id":    "OPENSKY_CLIENT_ID",
    "opensky_client_secret": "OPENSKY_CLIENT_SECRET",
}

_dotenv_loaded = False


def load_env() -> None:
    """Read the project `.env` into os.environ, exactly once per process.

    Every entry point that starts the app (main.py, the dashboard, the flight
    tracker) calls this first, so a module that reads a database password with
    `os.environ[...]` sees the same values as one that uses `get()` below.

    `override=False` is deliberate: a value the user exported in their shell
    wins over the file, so a one-off `set GEMINI_API_KEY=...` is not silently
    undone by a stale `.env`.
    """
    global _dotenv_loaded
    if _dotenv_loaded:
        return
    _dotenv_loaded = True
    try:
        from dotenv import load_dotenv  # python-dotenv
        load_dotenv(dotenv_path=_env_path(), override=False)
    except Exception:
        # dotenv missing or the file is unreadable: os.environ still works, and
        # the legacy JSON fallback below keeps the app running.
        pass


def _legacy_config() -> dict:
    """The old JSON, read lazily and defensively. Never raises."""
    try:
        import json
        path = _project_root() / "config" / "api_keys.json"
        if not path.exists():
            return {}
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def get(field: str, *, default: str = "") -> str:
    """Resolve one secret by its config key (e.g. 'gemini_api_key').

    Returns ``default`` when nothing is configured. The returned value is
    stripped of surrounding whitespace; an all-whitespace value counts as unset.
    """
    load_env()
    env_name = SECRET_FIELDS.get(field)

    if env_name:
        value = (os.environ.get(env_name) or "").strip()
        if value:
            return value

    # openrouter_api_key is also read directly from the environment by
    # core/coding_client.py under its own name; honour that spelling too.
    if field == "openrouter_api_key":
        value = (os.environ.get("OPENROUTER_API_KEY") or "").strip()
        if value:
            return value

    legacy = _legacy_config().get(field)
    if isinstance(legacy, str) and legacy.strip():
        return legacy.strip()

    # OpenSky kept its own credentials.json next to the flight tracker.
    if field in ("opensky_client_id", "opensky_client_secret"):
        try:
            import json
            path = _project_root() / "flight_tracker" / "credentials.json"
            data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
            key = "clientId" if field == "opensky_client_id" else "clientSecret"
            value = str(data.get(key) or "").strip()
            if value:
                return value
        except Exception:
            pass

    return default


def has(field: str) -> bool:
    """True when a secret resolves to a non-empty value."""
    return bool(get(field))


def env_name_for(field: str) -> str:
    """The environment variable name that backs a config key (or the key itself)."""
    return SECRET_FIELDS.get(field, field.upper())


def redact(value: str, *, keep: int = 4) -> str:
    """Safe display form: 'AQ.A...' style. Never returns the full value."""
    text = (value or "").strip()
    if not text:
        return "(not set)"
    if len(text) <= keep:
        return "*" * len(text)
    return text[:keep] + "\u2026" + "*" * 6


def _dotenv_names() -> set[str]:
    """Names assigned a non-empty value in the project `.env`, read directly.

    `load_env()` copies `.env` into os.environ, after which a value from the
    file is indistinguishable from one exported in the shell – and the panel
    then told every user their keys came "from environment" when they had just
    typed them into `.env`. Parsing the file is the only honest way to attribute
    the source. Quotes and surrounding whitespace are stripped; comments and
    blank values are ignored.
    """
    names: set[str] = set()
    try:
        if not _env_path().exists():
            return names
        for raw in _env_path().read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            name, _, value = line.partition("=")
            if value.strip().strip('"').strip("'").strip():
                names.add(name.strip())
    except Exception:
        pass
    return names


def audit() -> dict[str, dict]:
    """Status of every registered secret, for the Settings panel.

    Returns ``{config_key: {env: NAME, set: bool, source: 'env'|'dotenv'|'config'|''}}``.
    Values are never included.

    `source` is what the UI shows next to a key, so it must be accurate:
    'env' for a real process variable, 'dotenv' for the project `.env`,
    'config' for a value still sitting in the legacy JSON.
    """
    load_env()
    in_dotenv = _dotenv_names()
    out: dict[str, dict] = {}
    for field, env_name in SECRET_FIELDS.items():
        from_env = bool((os.environ.get(env_name) or "").strip())
        legacy = _legacy_config().get(field)
        in_config = isinstance(legacy, str) and bool(legacy.strip())
        if env_name in in_dotenv:
            source = "dotenv"
        elif from_env:
            source = "env"
        elif in_config:
            source = "config"
        else:
            source = ""
        out[field] = {
            "env": env_name,
            "set": from_env or in_config or bool(get(field)),
            "source": source,
        }
    return out


def mask_config_secrets(data: dict) -> dict:
    """The config dict safe to show in a UI or log: secrets replaced by markers.

    Every key in SECRET_FIELDS becomes ``"(in .env)"`` when it is non-empty and
    ``""`` when it is not, so a screenshot of the settings page never leaks a key.
    """
    clean = dict(data or {})
    for name in SECRET_FIELDS:
        if name in clean:
            clean[name] = "(in .env)" if str(clean.get(name) or "").strip() else ""
    return clean


def clear_legacy_secrets() -> list[str]:
    """Delete every registry secret from config/api_keys.json.

    Used by the migration script and by the Settings panel's "move secrets to
    .env" button. Returns the names of the fields that were removed. Atomic
    write, same as every other config change.
    """
    from memory.config_manager import CONFIG_FILE, ensure_config_dir, _atomic_write_json

    ensure_config_dir()
    if not CONFIG_FILE.exists():
        return []
    import json
    try:
        data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except Exception:
        return []
    if not isinstance(data, dict):
        return []
    removed = [name for name in SECRET_FIELDS if name in data]
    if removed:
        for name in removed:
            data.pop(name, None)
        _atomic_write_json(CONFIG_FILE, data)
    return removed
