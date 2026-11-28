"""The sandbox: folder allowlist, command risk, and the two ways to run code.

THE RULE THAT MAKES THIS SAFE

    Every path the agent touches is resolved to its canonical form and must sit
    inside a folder the user explicitly shared. `..` segments, symlinks and
    junctions are all resolved BEFORE the check, so `Downloads/../Users/x/.ssh`
    cannot pass by looking like it starts with `Downloads`. That is the whole of
    the filesystem guarantee, and it is enforced here rather than in the planner
    prompt: a prompt is a request, this is a check.

RISK CLASSES

    Each command is classified into one of four bands, and the band decides what
    the gate does with it:

        safe     reading, listing, hashing, a single-file copy/move within the
                 allowlist. Runs without asking when the plan is approved.
        write    creates, renames, moves or deletes files, installs a package.
                 Always shown individually before it runs.
        system   changes machine state: services, registry, firewall, users,
                 scheduled tasks, power. Never auto-approved, even by
                 "Always Allow" — the user must press the button each time.
        blocked  refuses outright: disk formatting, privilege escalation,
                 credential exfiltration, disabling the antivirus, piping a
                 download into a shell, and anything that would run outside the
                 allowlist.

    Classification is deliberately conservative and heuristic, and it FAILS
    CLOSED: a command it cannot place is `system`, not `safe`.

TWO EXECUTION PRIMITIVES, ON PURPOSE

    `run_shell`   a real CLI, which is what the brief asks for and what makes
                  bulk file work fast.
    `run_python`  a subprocess, not `exec()` in this process. A subprocess can be
                  killed on timeout, cannot poison JARVIS's own interpreter, and
                  its stdout is the observation the critic reads. The cost is one
                  process spawn, which is nothing next to a mistake in `exec()`.

    Both run with `CREATE_NO_WINDOW` on Windows (the project already patches
    Popen globally in main.py; this module must not depend on that, so it passes
    the flag itself) and with cwd pinned to the allowed root so a relative path
    in a command cannot wander.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional

BASE_DIR = Path(__file__).resolve().parents[3]
CONFIG_DIR = BASE_DIR / "config"
CONFIG_PATH = CONFIG_DIR / "computer_use.json"

SAFE, WRITE, SYSTEM, BLOCKED = "safe", "write", "system", "blocked"
_RANK = {SAFE: 0, WRITE: 1, SYSTEM: 2, BLOCKED: 3}

DEFAULT_TIMEOUT = 120
MAX_TIMEOUT = 900
MAX_OUTPUT = 20000


# ── configuration ────────────────────────────


def _default_config() -> dict:
    home = Path.home()
    return {
        "folders": [],
        # Shapes the user has approved for the whole session ("Always Allow").
        # Stored as normalised command prefixes, never as raw strings, so a later
        # command cannot ride in on a broader one it merely starts with.
        "always_allow": [],
        "suggested": [
            {"label": "Downloads", "path": str(home / "Downloads")},
            {"label": "Documents", "path": str(home / "Documents")},
            {"label": "Desktop", "path": str(home / "Desktop")},
        ],
    }


def load_config() -> dict:
    cfg = _default_config()
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            cfg.update({k: v for k, v in data.items() if k in cfg})
    except (OSError, json.JSONDecodeError):
        pass
    if not isinstance(cfg.get("folders"), list):
        cfg["folders"] = []
    if not isinstance(cfg.get("always_allow"), list):
        cfg["always_allow"] = []
    return cfg


def save_config(cfg: dict) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2), encoding="utf-8")


def allowed_roots() -> list[Path]:
    roots = []
    for raw in load_config().get("folders", []):
        try:
            p = Path(str(raw)).expanduser().resolve()
        except (OSError, RuntimeError):
            continue
        if p.is_dir():
            roots.append(p)
    return roots


def add_folder(path: str, persist: bool = True) -> tuple[bool, str]:
    """Share a folder. Returns (ok, message). Refuses the dangerous shortcuts."""
    try:
        p = Path(str(path)).expanduser().resolve()
    except (OSError, RuntimeError) as exc:
        return False, f"Could not resolve '{path}': {exc}"
    if not p.is_dir():
        return False, f"'{p}' is not a folder."
    # Sharing a whole drive or the user profile is equivalent to no sandbox at
    # all, and sharing a system directory would let a "rename receipts" task
    # reach the system folder. Both are refused with the reason.
    if p.parent == p:
        return False, (f"Refusing to share the whole drive '{p}'. Share a specific "
                       f"folder inside it instead.")
    protected = [Path(os.environ.get("SystemRoot", r"C:\Windows")),
                 Path(os.environ.get("ProgramFiles", r"C:\Program Files")),
                 Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))]
    for guard in protected:
        try:
            if p == guard or guard in p.parents:
                return False, f"'{p}' is a system folder and cannot be shared."
        except (OSError, ValueError):
            pass
    cfg = load_config()
    roots = {str(Path(str(r)).expanduser().resolve()) for r in cfg.get("folders", [])}
    roots.add(str(p))
    cfg["folders"] = sorted(roots)
    if persist:
        save_config(cfg)
    return True, f"Shared {p}"


def remove_folder(path: str) -> tuple[bool, str]:
    try:
        p = Path(str(path)).expanduser().resolve()
    except (OSError, RuntimeError):
        return False, f"Could not resolve '{path}'."
    cfg = load_config()
    before = len(cfg.get("folders", []))
    cfg["folders"] = [r for r in cfg.get("folders", [])
                      if Path(str(r)).expanduser().resolve() != p]
    save_config(cfg)
    return (len(cfg["folders"]) < before,
            f"No longer sharing {p}" if len(cfg["folders"]) < before
            else f"{p} was not shared.")


# ── path containment ────────────────────────


class OutsideSandbox(Exception):
    """A path resolved outside every shared folder."""


def resolve_in_sandbox(raw: str, must_exist: bool = False) -> Path:
    """Resolve `raw` and require it to live inside a shared folder.

    Canonicalises first (so `..`, symlinks and junctions are already collapsed),
    then compares against each root with `is_relative_to`. String prefix checks —
    `str(path).startswith(str(root))` — would accept `Downloads_evil` for a root
    of `Downloads`; path relationships do not.
    """
    if not str(raw or "").strip():
        raise OutsideSandbox("No path was given.")
    roots = allowed_roots()
    if not roots:
        raise OutsideSandbox(
            "No folder is shared with me yet. Add one in Settings > Computer Use, "
            "or say: 'share my Downloads folder'."
        )
    candidate = Path(str(raw)).expanduser()
    if not candidate.is_absolute():
        candidate = roots[0] / candidate
    try:
        resolved = candidate.resolve()
    except (OSError, RuntimeError) as exc:
        raise OutsideSandbox(f"Could not resolve '{raw}': {exc}") from exc

    for root in roots:
        if resolved == root or root in resolved.parents:
            if must_exist and not resolved.exists():
                raise FileNotFoundError(str(resolved))
            return resolved
    listing = ", ".join(str(r) for r in roots)
    raise OutsideSandbox(
        f"'{resolved}' is outside the folders you shared ({listing}). "
        f"Share that folder first if you want me to work in it."
    )


def paths_in_text(command: str) -> list[str]:
    """Path-like tokens in a command, for containment checking."""
    found = []
    try:
        tokens = shlex.split(command, posix=False)
    except ValueError:
        tokens = command.split()
    for token in tokens:
        token = token.strip('"\'')
        if not token or token.startswith("-"):
            continue
        looks_like_path = (
            re.match(r"^[A-Za-z]:[\\/]", token)
            or token.startswith(("/", "\\", "~", "."))
            or "\\" in token
            or "/" in token
        )
        if looks_like_path and len(token) > 1:
            found.append(token)
    return found


# ── command risk ────────────────────────────

# Refused outright. Ordered most-specific first; the first match wins.
_BLOCKED = [
    (r"\bformat\s+[a-z]:", "formatting a drive destroys everything on it"),
    (r"\bdiskpart\b", "raw disk editing can destroy a drive"),
    (r"\bcipher\s+/w\b", "this wipes free space beyond recovery"),
    (r"\b(vssadmin|wbadmin)\b.*\bdelete\b", "this deletes system backups"),
    (r"\bbcdedit\b", "this edits the boot configuration"),
    (r"rm\s+(-\w*\s+)*-?[rR].*\s+(/|\*)\s*$", "this deletes from the filesystem root"),
    (r"\bdel\s+/[fsq]\b.*\b[a-z]:\\\s*$", "this deletes from the drive root"),
    (r"remove-item\b.*-recurse.*\b[a-z]:\\?\s*$", "this deletes from the drive root"),
    (r"\bnet\s+user\b.*\/add", "this creates machine accounts"),
    (r"\bnet\s+localgroup\s+administrators\b.*\/add", "this grants administrator rights"),
    (r"\breg\s+delete\b.*\bHKLM\b", "this edits the machine-wide registry"),
    (r"\bnetsh\s+firewall\b.*\b(disable|off)\b", "this disables the firewall"),
    (r"\bsc\s+(config|delete)\b", "this edits or deletes a Windows service"),
    (r"\bschtasks\b.*\/create", "this installs a scheduled task that survives reboots"),
    (r"\bset-mppreference\b.*-disablerealtimemonitoring", "this disables antivirus protection"),
    (r"\battrib\b.*\s\+[shr]\b.*\b[a-z]:\\", "this changes system file attributes"),
    (r"curl[^|;&]*\|\s*(ba|z|da)?sh\b", "this pipes a download straight into a shell"),
    (r"(iwr|invoke-webrequest|wget)[^|;&]*\|\s*(iex|invoke-expression)", "this runs downloaded code"),
    (r"\bsudo\b|\brunas\b|start-process\s+.*-verb\s+runas", "this escalates privileges"),
    (r"\b(mimikatz|procdump|lsass)\b", "this targets credential storage"),
    (r"\b(type|cat|get-content)\b.*\.(ssh|aws|kdbx|pem)\b", "this reads credential files"),
    (r"\bicacls\b.*\/grant\b.*everyone", "this opens a folder to every account"),
    (r"\bchmod\s+777\b", "this makes a file world-writable"),
    (r":\(\)\s*\{\s*:\|:&\s*\}\s*;:", "fork bomb"),
    (r"\bshutdown\b|\brestart-computer\b", "machine power changes belong to the settings tool"),
]

_SYSTEM = [
    (r"\breg\s+(add|import|delete)\b", "registry change"),
    (r"\bnetsh\b", "network configuration"),
    (r"\bschtasks\b", "scheduled task"),
    (r"\bsc\s+(start|stop|create)\b", "service control"),
    (r"\bnet\s+(start|stop|share|use)\b", "network/service control"),
    (r"\bset-service\b|\bstart-service\b|\bstop-service\b", "service control"),
    (r"\b(install-package|install-module|choco\s+install|winget\s+install)\b", "installs software"),
    (r"\bpip\s+install\b|\bnpm\s+install\s+-g\b", "installs software"),
    (r"\bset-executionpolicy\b", "changes PowerShell's security policy"),
    (r"\bwsl\b", "runs outside Windows"),
]

_WRITE = [
    (r"\b(move|mv|move-item)\b", "moves files"),
    (r"\b(remove-item|rm|del|erase|rmdir|rd)\b", "deletes files"),
    (r"\b(new-item|mkdir|md|touch)\b", "creates files or folders"),
    (r"\b(rename-item|ren|rename)\b", "renames files"),
    (r"\b(copy|cp|copy-item)\b", "copies files"),
    (r"\b(set-content|out-file|tee|>>|>)\b", "writes file contents"),
    (r"\bicacls\b|\battrib\b", "changes file permissions or attributes"),
    (r"\b(git\s+(clone|pull|checkout|reset))\b", "changes a working tree"),
]

_READ_ONLY_HINTS = [
    (r"^\s*(dir|ls|gci|get-childitem)\b", "listing a folder"),
    (r"^\s*(type|cat|get-content)\b", "reading a file"),
    (r"^\s*(where|which|where\.exe)\b", "locating a program"),
    (r"^\s*(git\s+(status|log|diff|show))\b", "inspecting a repo"),
    (r"^\s*(python\s+--version|node\s+--version)\b", "checking a version"),
]


@dataclass
class Risk:
    level: str
    reasons: list[str] = field(default_factory=list)

    @property
    def blocked(self) -> bool:
        return self.level == BLOCKED

    def to_dict(self) -> dict:
        return {"level": self.level, "reasons": self.reasons}


def classify_command(command: str) -> Risk:
    """Band a shell command. Fails closed: unplaceable -> system."""
    text = (command or "").strip()
    if not text:
        return Risk(BLOCKED, ["empty command"])
    low = text.lower()

    reasons = [why for pattern, why in _BLOCKED if re.search(pattern, low, re.IGNORECASE)]
    if reasons:
        return Risk(BLOCKED, reasons)

    reasons = [why for pattern, why in _SYSTEM if re.search(pattern, low, re.IGNORECASE)]
    if reasons:
        return Risk(SYSTEM, reasons)

    reasons = [why for pattern, why in _WRITE if re.search(pattern, low, re.IGNORECASE)]
    if reasons:
        return Risk(WRITE, reasons)

    for pattern, why in _READ_ONLY_HINTS:
        if re.search(pattern, low, re.IGNORECASE):
            return Risk(SAFE, [why])

    # Nothing recognised. Refuse to call it safe.
    return Risk(SYSTEM, ["unrecognised command — treated as system-level"])


def normalize_command(command: str) -> str:
    """The shape used for "Always Allow": lowercased, whitespace-collapsed."""
    return re.sub(r"\s+", " ", (command or "").strip().lower())


def is_always_allowed(command: str) -> bool:
    """True when the user approved this exact command shape before.

    Exact normalised equality, not a prefix match. A prefix match would let
    `git status; del *.txt` ride in on an approval for `git status`.
    """
    if classify_command(command).level in (SYSTEM, BLOCKED):
        # Machine-level changes are never sticky: the brief's "Always Allow" is
        # a convenience, not a way to pre-authorise a service change forever.
        return False
    key = normalize_command(command)
    return any(normalize_command(a) == key for a in load_config().get("always_allow", []))


def grant_always(command: str) -> None:
    cfg = load_config()
    key = normalize_command(command)
    if key and key not in cfg["always_allow"]:
        cfg["always_allow"].append(key)
        cfg["always_allow"] = cfg["always_allow"][-100:]
        save_config(cfg)


# ── execution ───────────────────────────────


@dataclass
class Observation:
    ok: bool
    stdout: str
    stderr: str
    code: int
    seconds: float
    command: str = ""
    skipped: str = ""

    def text(self, limit: int = MAX_OUTPUT) -> str:
        body = (self.stdout or "").strip() or (self.stderr or "").strip()
        if len(body) > limit:
            body = body[:limit] + f"\n… ({len(body) - limit} more characters)"
        return body

    def to_dict(self) -> dict:
        return {
            "ok": self.ok, "code": self.code, "seconds": round(self.seconds, 2),
            "stdout": (self.stdout or "")[:MAX_OUTPUT],
            "stderr": (self.stderr or "")[:4000],
            "command": self.command, "skipped": self.skipped,
        }


def _no_window() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def _python_command() -> list[str] | None:
    """Find a real Python runtime, rejecting Windows Store execution aliases.

    In a source checkout, the interpreter running JARVIS is the most reliable
    child runtime (PATH may put the Store alias ahead of it). Frozen builds use
    an installed Python when available; the app's own exe is not a Python CLI.
    """
    candidates: list[list[str]] = []
    current = Path(sys.executable)
    if (not getattr(sys, "frozen", False)
            and current.name.casefold() in {"python.exe", "pythonw.exe", "python"}
            and current.is_file()):
        candidates.append([str(current)])

    local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    python_root = local / "Programs" / "Python"
    try:
        candidates.extend([[str(path)] for path in sorted(
            python_root.glob("Python*/python.exe"), reverse=True) if path.is_file()])
    except OSError:
        pass

    for name in ("python", "python3"):
        located = shutil.which(name)
        if located and "\\windowsapps\\" not in located.casefold():
            candidates.append([located])
    launcher = shutil.which("py")
    if launcher:
        candidates.append([launcher, "-3"])

    seen: set[tuple[str, ...]] = set()
    for command in candidates:
        key = tuple(part.casefold() for part in command)
        if key in seen:
            continue
        seen.add(key)
        try:
            probe = subprocess.run(
                command + ["-c", "import sys; print(sys.version_info[0])"],
                capture_output=True, text=True, timeout=3,
                creationflags=_no_window(), encoding="utf-8", errors="replace",
            )
            if probe.returncode == 0 and probe.stdout.strip() == "3":
                return command
        except (OSError, subprocess.TimeoutExpired):
            continue
    return None


def run_shell(command: str, cwd: Optional[Path] = None,
              timeout: int = DEFAULT_TIMEOUT) -> Observation:
    """Run one command through the platform shell, inside a shared folder."""
    timeout = max(1, min(int(timeout or DEFAULT_TIMEOUT), MAX_TIMEOUT))
    roots = allowed_roots()
    workdir = cwd or (roots[0] if roots else None)
    if workdir is None:
        return Observation(False, "", "No folder is shared with me.", 1, 0.0, command)
    if os.name == "nt":
        argv = ["powershell", "-NoProfile", "-NonInteractive", "-Command", command]
    else:
        argv = ["/bin/sh", "-c", command]

    started = time.monotonic()
    try:
        proc = subprocess.run(
            argv, cwd=str(workdir), capture_output=True, text=True,
            timeout=timeout, creationflags=_no_window(),
            encoding="utf-8", errors="replace",
        )
    except subprocess.TimeoutExpired:
        return Observation(False, "", f"Timed out after {timeout}s.", 124,
                           time.monotonic() - started, command)
    except OSError as exc:
        return Observation(False, "", str(exc), 1, time.monotonic() - started, command)
    return Observation(proc.returncode == 0, proc.stdout, proc.stderr,
                       proc.returncode, time.monotonic() - started, command)


def run_python(code: str, cwd: Optional[Path] = None,
               timeout: int = DEFAULT_TIMEOUT,
               env: Optional[dict] = None) -> Observation:
    """Run Python in a fresh interpreter, never in JARVIS's own process.

    `env` is ADDED to a small allowlist copy of the parent environment rather
    than merged into os.environ, so a per-step setting (the dry-run switch) cannot
    leak into every later call. The child deliberately does not inherit the full
    user environment: it gets what Python needs to start, nothing more.
    """
    timeout = max(1, min(int(timeout or DEFAULT_TIMEOUT), MAX_TIMEOUT))
    roots = allowed_roots()
    workdir = cwd or (roots[0] if roots else None)
    if workdir is None:
        return Observation(False, "", "No folder is shared with me.", 1, 0.0, "python")

    child_env = {k: v for k, v in os.environ.items()
                 if k in ("PATH", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "TEMP",
                          "TMP", "PATHEXT", "COMSPEC", "USERPROFILE", "HOMEDRIVE",
                          "HOMEPATH", "LOCALAPPDATA", "APPDATA", "PYTHONPATH")}
    child_env["PYTHONIOENCODING"] = "utf-8"
    child_env.update({str(k): str(v) for k, v in (env or {}).items()})

    py = _python_command()
    if py is None:
        return Observation(
            False, "", "A usable Python 3 runtime was not found. Install Python or repair the Windows app execution alias.",
            1, 0.0, "python",
        )
    started = time.monotonic()
    try:
        proc = subprocess.run(
            py + ["-X", "utf8", "-c", code], cwd=str(workdir),
            capture_output=True, text=True, timeout=timeout, env=child_env,
            creationflags=_no_window(), encoding="utf-8", errors="replace",
        )
    except subprocess.TimeoutExpired:
        return Observation(False, "", f"Timed out after {timeout}s.", 124,
                           time.monotonic() - started, "python")
    except OSError as exc:
        return Observation(False, "", str(exc), 1, time.monotonic() - started, "python")
    return Observation(proc.returncode == 0, proc.stdout, proc.stderr,
                       proc.returncode, time.monotonic() - started, "python")


# ── read-only inventory (used to ground the planner) ────────────────────────


def inventory(limit: int = 120) -> str:
    """A compact listing of the shared folders, for the planner's context.

    Deliberately shallow and bounded: the planner needs to know what exists, not
    read the user's files. Full contents are read later, by a step, on purpose.
    """
    roots = allowed_roots()
    if not roots:
        return "No folders are shared."
    lines = []
    for root in roots:
        lines.append(f"{root}:")
        shown = 0
        try:
            for entry in sorted(root.iterdir(), key=lambda p: p.name.lower()):
                if entry.name.startswith("."):
                    continue
                kind = "dir " if entry.is_dir() else "file"
                size = ""
                if entry.is_file():
                    try:
                        size = f" ({entry.stat().st_size:,} B)"
                    except OSError:
                        size = ""
                lines.append(f"  {kind} {entry.name}{size}")
                shown += 1
                if shown >= limit:
                    lines.append("  … (truncated)")
                    break
        except OSError as exc:
            lines.append(f"  (cannot read: {exc})")
    return "\n".join(lines)


# ── file helpers the executor uses for the common verbs ─────────────────────


def sha_of(path: Path, chunk: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(chunk), b""):
            digest.update(block)
    return digest.hexdigest()


def unique_path(dest: Path) -> Path:
    """`name (2).ext` when `name.ext` is taken — never silently overwrite."""
    if not dest.exists():
        return dest
    stem, suffix = dest.stem, dest.suffix
    for n in range(2, 1000):
        candidate = dest.with_name(f"{stem} ({n}){suffix}")
        if not candidate.exists():
            return candidate
    return dest.with_name(f"{stem} ({int(time.time())}){suffix}")
