"""
core/permissions.py — per-tool permission profiles (#13).

WHY
    The confirm gate answered one question: "is this irreversible?" Shutdown,
    restart and WiFi asked; everything else ran. That is the right default for a
    single user on their own machine, and the wrong answer for a shared or
    family machine, where the question is not "can this be undone?" but "is this
    person allowed to do it at all?"

    Between the two poles — auto-run and human-gated — there was nothing. This
    module is that middle ground: a per-tool policy, stored in config, consulted
    before dispatch.

THREE PROFILES
    auto     — run immediately (the old default for reversible things)
    confirm  — put it behind the UI confirm gate first (core/confirm.py)
    deny     — refuse with a spoken reason (shared / parental machines)

WHAT THIS DOES *NOT* DO
    It does not weaken the confirm gate. The confirm token is still issued by the
    interface (core/confirm.py), never by the model. A `confirm` profile routes
    the call through the same gate shutdown already uses; a `deny` profile simply
    never lets the call start. The model cannot raise its own permission — it can
    only ever find a tool refused.

    Default profile for an unlisted tool is `auto`, so existing behaviour is
    unchanged until a profile is set. Shutdown/restart/WiFi keep their built-in
    confirm regardless of what this table says, because that gate protects the
    machine, not the household.
"""

from __future__ import annotations

from typing import Literal

Profile = Literal["auto", "confirm", "deny"]

# Built-in floor: these are ALWAYS confirm-gated, and a config entry saying
# "auto" is ignored for them. The reason is mechanical, not moral — a shutdown
# cannot be undone, so it can never skip the one gate that covers the
# irreversible. (See core/confirm.py.)
#
# selfcheck.apply belongs here for the same mechanical reason: it rewrites the
# assistant's own source. Even though the applier snapshots first and can be
# rolled back, letting the model self-approve a source edit is exactly the
# failure mode this gate exists to prevent - a bad reflection at 3 AM must not
# be able to rewrite the code that implements the safety gate. The model can
# scan, stage and preview freely (read-only or staging-only); only a human can
# press CONFIRM to write source.
INTERNAL_CONFIRM_TOOLS = {
    "shutdown", "restart", "toggle_wifi", "shutdown_jarvis",
    "selfcheck_apply", "video_creator",
}
ALWAYS_CONFIRM = INTERNAL_CONFIRM_TOOLS | {"opencode_run"}

_PROFILES: dict[str, Profile] = {}
_DEFAULT: Profile = "auto"


def load_from_config(cfg: dict | None) -> None:
    """Read {tool_name: profile} from the api_keys.json blob. Never raises."""
    global _PROFILES, _DEFAULT
    try:
        table = (cfg or {}).get("tool_permissions")
        if isinstance(table, dict):
            clean: dict[str, Profile] = {}
            for name, prof in table.items():
                p = str(prof).strip().lower()
                if p in ("auto", "confirm", "deny"):
                    clean[str(name)] = p          # type: ignore[assignment]
            _PROFILES = clean
        default = str((cfg or {}).get("tool_permission_default", "auto")).lower()
        _DEFAULT = default if default in ("auto", "confirm", "deny") else "auto"   # type: ignore[assignment]
    except Exception:
        _PROFILES, _DEFAULT = {}, "auto"


def profile_for(tool_name: str) -> Profile:
    """The effective profile for a tool, applying the built-in floor."""
    if tool_name in ALWAYS_CONFIRM:
        return "confirm"
    return _PROFILES.get(tool_name, _DEFAULT)


def is_denied(tool_name: str) -> bool:
    return profile_for(tool_name) == "deny"


def needs_confirm(tool_name: str) -> bool:
    return profile_for(tool_name) == "confirm"


def all_profiles() -> dict:
    """For the UI: every explicit profile plus the default."""
    return {"default": _DEFAULT, "tools": dict(_PROFILES)}
