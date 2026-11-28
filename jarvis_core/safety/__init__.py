"""Three-level action safety for every JARVIS action.

    from jarvis_core.safety import level_of, guard, ActionLevel

    level_of("system_health")      -> ActionLevel.SAFE
    level_of("delete_files")       -> ActionLevel.CONFIRM
    level_of("registry_write")     -> ActionLevel.RESTRICTED

`guard()` is the single gate. It cannot be satisfied by a tool parameter —
CONFIRM and RESTRICTED both require a token minted by the interface
(`jarvis.security.approvals`), checked against the exact arguments.
"""

from jarvis_core.safety.policy import (
    ActionLevel,
    PROTECTED_DIRS,
    PROTECTED_FILES,
    Guard,
    GuardFailure,
    GuardResult,
    guard,
    is_protected,
    level_of,
    levels_table,
    register_level,
    validate_command,
)

__all__ = [
    "ActionLevel", "PROTECTED_DIRS", "PROTECTED_FILES", "Guard", "GuardFailure",
    "GuardResult", "guard", "is_protected", "level_of", "levels_table",
    "register_level", "validate_command",
]
