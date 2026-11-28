"""The single decision point for "is this action allowed, and what must happen first".

WHY A TABLE AND NOT A FUNCTION PER TOOL
    A scattered `if dangerous:` check is how the old confirmation gate ended up
    covering two actions out of fifty. One table means the whole surface can be
    reviewed at once, printed in the UI, and asserted in a test — and a new tool
    that forgets to register is SAFE only because SAFE means *read-only*, so the
    failure mode errs toward "did not change anything".

THE THREE LEVELS
    SAFE        read-only information and diagnostics. Runs immediately.
    CONFIRM     file changes, cleanup, installs, settings, process stops.
                Requires a UI-minted approval token bound to the arguments.
    RESTRICTED  admin/elevated operations, registry writes, security settings,
                anything irreversible or destructive. Same token PLUS a
                protected-path refusal and a mandatory backup/rollback path.

WHAT A MODEL CANNOT DO
    Pass `confirmed=True`. There is no such parameter. The ONLY way a CONFIRM
    or RESTRICTED action runs is with a token that `approvals.mint()` created,
    and `mint()` is reachable only from the interface (tests assert that no tool
    module imports it).
"""

from __future__ import annotations

import enum
import os
import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Optional


class ActionLevel(enum.IntEnum):
    SAFE = 1
    CONFIRM = 2
    RESTRICTED = 3

    @property
    def label(self) -> str:
        return {1: "SAFE", 2: "CONFIRMATION", 3: "RESTRICTED"}[int(self)]


# ── protected locations ─────────────────────────────────────────────────────
# Anything an ordinary tool must never write to, whatever level it claims.
# Windir/System32/Program Files and the NT user hive are here because a mistake
# there is not "undo a file", it is "the machine stops booting".
def _win_env(name: str, fallback: str) -> str:
    return os.environ.get(name) or fallback


PROTECTED_DIRS: tuple[str, ...] = tuple(
    str(Path(p).resolve()) for p in (
        _win_env("WINDIR", r"C:\Windows"),
        _win_env("SystemRoot", r"C:\Windows"),
        r"C:\Program Files",
        r"C:\Program Files (x86)",
        r"C:\ProgramData\Microsoft",
        r"C:\$Recycle.Bin",
    ) if Path(p).exists()
)

PROTECTED_FILES: frozenset[str] = frozenset({
    "bootmgr", "ntldr", "bcd", "boot.ini", "pagefile.sys", "hiberfil.sys",
    "swapfile.sys", "ntuser.dat", "sam", "system", "security", "software",
})


def is_protected(path: str | os.PathLike[str]) -> bool:
    """True when writing to `path` must be refused outright (any level)."""
    try:
        resolved = Path(str(path)).expanduser().resolve()
    except Exception:
        return True                                   # unresolvable == not allowed
    name = resolved.name.casefold()
    if name in PROTECTED_FILES:
        return True
    for root in PROTECTED_DIRS:
        try:
            resolved.relative_to(Path(root))
            return True
        except (ValueError, OSError):
            continue
    return False


# ── the level table ─────────────────────────────────────────────────────────
_TABLE: dict[str, ActionLevel] = {
    # SAFE — read-only
    "system_info": ActionLevel.SAFE,
    "system_status": ActionLevel.SAFE,
    "system_health": ActionLevel.SAFE,
    "network_check": ActionLevel.SAFE,
    "agent_run": ActionLevel.SAFE,
    "performance_sample": ActionLevel.SAFE,
    "disk_scan": ActionLevel.SAFE,
    "disk_largest": ActionLevel.SAFE,
    "duplicate_scan": ActionLevel.SAFE,
    "cleanup_preview": ActionLevel.SAFE,
    "startup_list": ActionLevel.SAFE,
    "security_status": ActionLevel.SAFE,
    "pc_health_report": ActionLevel.SAFE,
    "logs_scan": ActionLevel.SAFE,
    "process_list": ActionLevel.SAFE,
    "model_health": ActionLevel.SAFE,
    "memory_search": ActionLevel.SAFE,
    "diagnostics_scan": ActionLevel.SAFE,
    "screen_capture": ActionLevel.SAFE,
    "automation_preview": ActionLevel.SAFE,
    "agent_status": ActionLevel.SAFE,

    # CONFIRM — changes something
    "file_write": ActionLevel.CONFIRM,
    "file_move": ActionLevel.CONFIRM,
    "file_copy": ActionLevel.CONFIRM,
    "file_rename": ActionLevel.CONFIRM,
    "file_delete": ActionLevel.CONFIRM,
    "file_recycle": ActionLevel.CONFIRM,
    "cleanup_run": ActionLevel.CONFIRM,
    "startup_toggle": ActionLevel.CONFIRM,
    "process_stop": ActionLevel.CONFIRM,
    "app_launch": ActionLevel.CONFIRM,
    "settings_change": ActionLevel.CONFIRM,
    "diagnostics_apply": ActionLevel.CONFIRM,
    "automation_run": ActionLevel.CONFIRM,
    "package_install": ActionLevel.CONFIRM,
    "duplicate_remove": ActionLevel.CONFIRM,

    # RESTRICTED — elevated / irreversible / security
    "registry_write": ActionLevel.RESTRICTED,
    "security_change": ActionLevel.RESTRICTED,
    "defender_toggle": ActionLevel.RESTRICTED,
    "firewall_change": ActionLevel.RESTRICTED,
    "service_control": ActionLevel.RESTRICTED,
    "system_power": ActionLevel.RESTRICTED,
    "system_reset": ActionLevel.RESTRICTED,
    "shell_execute": ActionLevel.RESTRICTED,
    "disk_format": ActionLevel.RESTRICTED,
    "driver_install": ActionLevel.RESTRICTED,
}


def register_level(action: str, level: ActionLevel) -> None:
    """Declare a new action's level. Called once per tool at import time."""
    _TABLE[str(action)] = ActionLevel(level)


def level_of(action: str) -> ActionLevel:
    """The declared level; unknown actions are treated as CONFIRM, never SAFE.

    Failing closed matters: a typo in an action name must not silently turn a
    destructive operation into an auto-run one.
    """
    return _TABLE.get(str(action), ActionLevel.CONFIRM)


def levels_table() -> dict[str, str]:
    """Printable snapshot for the Security page."""
    return {k: v.label for k, v in sorted(_TABLE.items(), key=lambda kv: (kv[1], kv[0]))}


# ── command validation ──────────────────────────────────────────────────────
_ALLOWED_BINARIES = frozenset({
    "python", "python3", "pip", "git", "node", "npm", "defender", "netsh",
    "sc", "tasklist", "systeminfo", "ipconfig", "ping", "where", "winget",
    "powershell", "cmd", "chkdsk", "sfc", "dism", "wmic",
})

# Anything that makes a command string dangerous on its own, independent of the
# binary. Checked on the RAW text before splitting, because `; rm -rf` only
# appears after a split.
_FORBIDDEN_FRAGMENTS = (
    "rm -rf /", "format c:", "del /f /s /q c:\\", "rd /s /q c:\\",
    "registry delete hklm", ":(){", "mv /* ", "chmod -r 777 /",
    "vssadmin delete shadows", "cipher /w", "diskpart",
)

_SAFE_ARG = re.compile(r"^[A-Za-z0-9_\-\.:/\\=@+,~%$\"{}\[\] ]*$")


def validate_command(command: str | Iterable[str], *,
                     allow_shell: bool = False) -> tuple[bool, str]:
    """Is this command safe to hand to a subprocess? (ok, reason-if-not).

    Defence in depth, not a sandbox: JARVIS never builds a shell string from
    model output. This function exists so the *few* places that do run a
    subprocess can refuse the obvious catastrophes and report why.
    """
    if isinstance(command, str):
        text = command
        if not allow_shell and any(t in text for t in ("|", ">", "<", "&&", "||", "`")):
            return False, "shell metacharacters are not allowed here"
        parts = [text]
    else:
        parts = [str(p) for p in command]
        text = " ".join(parts)

    if not text.strip():
        return False, "empty command"
    low = text.casefold()
    for frag in _FORBIDDEN_FRAGMENTS:
        if frag in low:
            return False, f"refused: contains '{frag}'"
    if not allow_shell:
        for arg in parts[1:]:
            if not _SAFE_ARG.match(arg):
                return False, f"argument contains unsafe characters: {arg[:40]!r}"
    first = Path(parts[0]).name.casefold()
    first = re.sub(r"\.exe$|\.cmd$|\.bat$|\.com$", "", first)
    if first and first not in _ALLOWED_BINARIES and not Path(parts[0]).is_absolute():
        # Unknown binary names are allowed only when they are actual files on
        # disk (a local script), so `somescript.bat` in the project works and a
        # typo'd system command does not.
        if not Path(parts[0]).exists():
            return False, f"'{first}' is not an allow-listed program"
    return True, ""


# ── the gate ────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class GuardResult:
    allowed: bool
    level: ActionLevel
    reason: str = ""
    needs_approval: bool = False
    token: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return {"allowed": self.allowed, "level": int(self.level),
                "level_label": self.level.label, "reason": self.reason,
                "needs_approval": self.needs_approval, "token": self.token}


class GuardFailure(PermissionError):
    """Raised by `guard(..., raise_on_fail=True)` with the same details."""

    def __init__(self, result: GuardResult) -> None:
        super().__init__(f"{result.level.label}: {result.reason}")
        self.result = result


@dataclass
class Guard:
    """Stateful gate: who mints approvals, and what was executed (audit)."""

    mint: Any = None                     # callable(action, payload, label=) -> Approval
    verify: Any = None                   # callable(token, action, payload) -> raises/None
    journal: Any = None                  # callable(kind, label, reversible=..., detail=...)
    extra_levels: dict[str, ActionLevel] = field(default_factory=dict)

    def _level(self, action: str) -> ActionLevel:
        if action in self.extra_levels:
            return self.extra_levels[action]
        return level_of(action)

    def check(self, action: str, payload: dict[str, Any] | None = None, *,
              token: str = "", paths: Iterable[str] = ()) -> GuardResult:
        payload = dict(payload or {})
        level = self._level(action)

        for p in list(paths) + list(payload.get("paths") or []):
            if is_protected(p):
                return GuardResult(False, level,
                                   f"refused: {p} is a protected system location",
                                   needs_approval=False)

        cmd = payload.get("command")
        if cmd and level >= ActionLevel.CONFIRM:
            ok, why = validate_command(cmd, allow_shell=bool(payload.get("allow_shell")))
            if not ok:
                return GuardResult(False, level, why)

        if level == ActionLevel.SAFE:
            return GuardResult(True, level, "read-only")

        if not token:
            return GuardResult(
                False, level,
                f"{level.label} action requires approval from the interface",
                needs_approval=True)

        if self.verify is None:
            return GuardResult(False, level,
                               "no approval verifier is configured", needs_approval=True)
        try:
            self.verify(str(token), action, payload)
        except Exception as exc:                     # PermissionError from approvals
            return GuardResult(False, level, f"approval refused: {exc}",
                               needs_approval=True)
        return GuardResult(True, level, "approved")

    def request(self, action: str, payload: dict[str, Any] | None = None, *,
                label: str = "") -> GuardResult:
        """Start an approval flow: mint a token the UI can show to the user."""
        level = self._level(action)
        if level == ActionLevel.SAFE:
            return GuardResult(True, level, "read-only")
        if self.mint is None:
            return GuardResult(False, level, "no approval mint is configured",
                               needs_approval=True)
        approval = self.mint(str(action), dict(payload or {}),
                             label=label or str(action).replace("_", " "))
        return GuardResult(False, level,
                           "approval required", needs_approval=True,
                           token=getattr(approval, "token", None))

    def execute(self, action: str, payload: dict[str, Any] | None = None, *,
                token: str = "", paths: Iterable[str] = (),
                raise_on_fail: bool = False) -> GuardResult:
        result = self.check(action, payload, token=token, paths=paths)
        self._audit(action, payload or {}, result)
        if not result.allowed and raise_on_fail:
            raise GuardFailure(result)
        return result

    def _audit(self, action: str, payload: dict[str, Any], result: GuardResult) -> None:
        if self.journal is None:
            return
        try:
            self.journal(
                kind="guard",
                label=f"{result.level.label} {action}: "
                      f"{'allowed' if result.allowed else 'refused'}",
                reversible=False,
                detail=str({"reason": result.reason[:160],
                            "keys": sorted(payload.keys())})[:300],
            )
        except Exception:
            pass


_DEFAULT = Guard()


def _default_guard() -> Guard:
    """Lazily bind the real approval + journal implementations.

    Imported lazily so `safety` stays importable with no Qt and no project
    runtime — which is what lets its tests run in a bare interpreter.
    """
    global _DEFAULT
    if _DEFAULT.mint is not None:
        return _DEFAULT
    try:
        from jarvis.security import approvals as ap
        _DEFAULT.mint = ap.mint
        _DEFAULT.verify = lambda tok, act, payload: ap.require(tok, act, payload)
    except Exception:
        _DEFAULT.mint = None
    try:
        from core import journal as jr

        def _journal(kind: str, label: str, reversible: bool = False, detail: str = "") -> None:
            jr.record(kind=kind, label=label, reversible=reversible, detail=detail)
        _DEFAULT.journal = _journal
    except Exception:
        pass
    return _DEFAULT


def guard() -> Guard:
    """The process-wide guard used by tools and the AI agents."""
    return _default_guard()


def reset_for_tests() -> None:
    """Drop the bound mint/verify so tests can install fakes."""
    global _DEFAULT
    _DEFAULT = Guard()
