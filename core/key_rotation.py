"""Secure API-key rotation workflow for JARVIS.

Provider keys must be created/revoked at their provider dashboards. This module
handles the local replacement safely: private prompts, format validation,
atomic config updates, and hash-only audit metadata.
"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from core.exceptions import ConfigError
from memory import config_manager

ROTATABLE_KEYS = {
    "gemini_api_key": "Gemini",
    "openrouter_api_key": "OpenRouter",
    "tmdb_api_key": "TMDB",
}
_AUDIT_FILE = config_manager.CONFIG_DIR / "key_rotation_audit.json"


def _fingerprint(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]


def _valid_key(name: str, value: str) -> bool:
    value = value.strip()
    if name == "gemini_api_key":
        return (value.startswith("AIza") and 35 <= len(value) <= 50) or (
            value.startswith("AQ.") and 30 <= len(value) <= 90
        )
    if name == "openrouter_api_key":
        return value.startswith("sk-or-") and len(value) >= 20
    if name == "tmdb_api_key":
        return len(value) >= 20 and value.isalnum()
    return False


def _load_audit() -> list[dict]:
    try:
        data = json.loads(_AUDIT_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data = data.get("entries", [])
        return data if isinstance(data, list) else []
    except Exception:
        return []


def rotate_keys(updates: dict[str, str]) -> dict[str, str]:
    """Atomically rotate selected keys and return only safe fingerprints."""
    if not updates:
        raise ConfigError("No replacement keys were supplied.")
    clean: dict[str, str] = {}
    for name, value in updates.items():
        if name not in ROTATABLE_KEYS:
            raise ConfigError(f"Unsupported key provider: {name}")
        value = str(value or "").strip()
        if not _valid_key(name, value):
            raise ConfigError(f"The replacement {ROTATABLE_KEYS[name]} key has an invalid format.")
        clean[name] = value

    before = config_manager.load_api_keys()
    config_manager._patch_config(**clean)
    audit = _load_audit()
    audit.append({
        "rotated_at": datetime.now(timezone.utc).isoformat(),
        "providers": {
            name: {
                "old_fingerprint": _fingerprint(str(before.get(name) or "")) if before.get(name) else None,
                "new_fingerprint": _fingerprint(value),
            }
            for name, value in clean.items()
        },
    })
    config_manager._atomic_write_json(_AUDIT_FILE, {"entries": audit})
    return {name: _fingerprint(value) for name, value in clean.items()}


def rotate_interactive() -> int:
    print("JARVIS API key rotation")
    print("Create/revoke keys at each provider dashboard first.")
    updates: dict[str, str] = {}
    for name, label in ROTATABLE_KEYS.items():
        value = getpass.getpass(f"New {label} key (leave blank to skip): ").strip()
        if value:
            updates[name] = value
    try:
        rotated = rotate_keys(updates)
    except ConfigError as error:
        print(f"Rotation failed: {error}", file=sys.stderr)
        return 1
    print("Rotated providers: " + ", ".join(sorted(rotated)))
    print("Only non-secret fingerprints were recorded locally.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Safely rotate JARVIS API keys.")
    parser.add_argument("--interactive", action="store_true", help="prompt privately for replacement keys")
    args = parser.parse_args()
    if not args.interactive:
        parser.error("use --interactive; provider keys cannot be accepted as command-line arguments")
    return rotate_interactive()


if __name__ == "__main__":
    raise SystemExit(main())
