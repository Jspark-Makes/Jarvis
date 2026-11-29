"""Auto-start registration for JARVIS.

Rebuilt from scratch. One implementation shared by every UI, so the WebEngine HUD
and the legacy Qt front end can never disagree about whether the assistant starts
with the machine.

Design rules
------------
* Per-user and reversible. A registry value on Windows, a LaunchAgent on macOS,
  a .desktop entry on Linux. Nothing here needs admin rights, and disabling
  removes exactly what enabling wrote.
* The log file has ONE writer. The previous version had the login wrapper echo a
  header into logs/autostart.log while launch_jarvis.cmd redirected to the same
  path, so every login produced "The process cannot access the file because it is
  being used by another process". The wrapper now writes its own separate boot
  record and never touches the launcher's log.
* Diagnostics must never brick auto-start. A missing optional dependency is
  reported, not treated as a reason to refuse to launch at all.
* Honest status. is_enabled() reports the real OS registration, and health()
  reports whether the last login launch actually worked - a toggle that reads
  "on" while the app crashes at login is worse than no toggle.

Public API
----------
    is_enabled()            -> bool            registration state, never raises
    set_enabled(bool)       -> Result          applies and reports reality
    health()                -> Result          did the last launch succeed?
    status()                -> dict            everything the UI needs
"""

from __future__ import annotations

import json
import os
import platform
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
_OS = platform.system()
_IS_WINDOWS = _OS == "Windows"

# Stable identifiers, so repeated toggles update in place rather than
# accumulating entries.
_WIN_TASK_NAME = "JARVIS_AI_Autostart"
_WIN_VBS_NAME = "launch_jarvis_silent.vbs"
_WIN_WRAPPER_NAME = "launch_autostart.cmd"
_MAC_LABEL = "com.jarvis.assistant"
_MAC_PLIST = "com.jarvis.assistant.plist"
_LINUX_DESKTOP = "jarvis.desktop"

_BOOT_RECORD = "logs/autostart_state.json"

ROOT = Path(__file__).resolve().parent.parent


@dataclass
class Result:
    """Outcome of an auto-start operation, in a form a UI can render directly.

    ``ok`` means the operation did what was asked. ``enabled`` is the state that
    actually resulted - read back from the OS, never assumed - so a rejected
    registry write cannot leave a lying toggle on screen.
    """

    ok: bool
    enabled: bool
    message: str
    detail: str = ""
    warnings: list = field(default_factory=list)

    def as_dict(self) -> dict:
        return asdict(self)

    def __iter__(self):
        # Backwards compatibility with the old (now_enabled, message) tuple
        # contract, so any caller not yet migrated keeps working.
        return iter((self.enabled, self.message))


# ── Paths ─────────────────────────────

def entry_point() -> Path:
    """The script that should be launched at login."""
    return ROOT / "main.py"


def launcher_path() -> Path:
    """The shell launcher a login should go through, so diagnostics, the
    single-instance lock and bounded restart all stay active."""
    return ROOT / ("launch_jarvis.cmd" if _IS_WINDOWS else "launch_jarvis.sh")


def wrapper_path() -> Path:
    """The generated Windows login wrapper (the .cmd the .vbs calls)."""
    return ROOT / _WIN_WRAPPER_NAME


def vbs_path() -> Path:
    """The silent launcher the Scheduled Task actually runs."""
    return ROOT / _WIN_VBS_NAME


def boot_record_path() -> Path:
    """Small JSON file recording the outcome of the last login launch."""
    return ROOT / _BOOT_RECORD


# ── Interpreter selection (Windows) ───────────────────

def _is_store_alias(path) -> bool:
    """True for a Microsoft Store 'App Execution Alias' python.

    Those live under \\WindowsApps\\ and are reparse points into a per-package
    folder. At login they frequently fail to resolve (alias not activated, PATH
    absent) and, even when they run, the Store sandbox redirects sys.executable
    and blocks GUI windows - so a registered command pointing at one is the
    usual reason auto-start silently does nothing.
    """
    low = str(path).lower().replace("/", "\\")
    return ("\\windowsapps\\" in low) or ("pythonsoftwarefoundation" in low)


def find_interpreter() -> str:
    """Best interpreter for an unattended login launch.

    Prefers pythonw.exe so no console window appears behind the HUD. On Windows
    this deliberately walks real install locations rather than trusting PATH,
    which at login may point at the Store stub.
    """
    if _IS_WINDOWS:
        candidates = []
        # 1. Project virtualenv - pins the exact dependency set the app was
        #    tested with, immune to system Python changing underneath it.
        for venv in (".venv", "venv"):
            base = ROOT / venv / "Scripts"
            candidates.append(base / "pythonw.exe")
            candidates.append(base / "python.exe")
        # 2. The interpreter currently running (usually the one that enabled
        #    auto-start), unless it is a Store alias.
        exe = Path(sys.executable)
        if not _is_store_alias(exe):
            candidates.append(exe.parent / "pythonw.exe")
            candidates.append(exe.parent / "python.exe")
        # 3. A real per-user python.org install, newest first.
        local = Path.home() / "AppData" / "Local" / "Programs" / "Python"
        if local.is_dir():
            for d in sorted(local.glob("Python3*"), reverse=True):
                candidates.append(d / "pythonw.exe")
                candidates.append(d / "python.exe")
        # 4. The py.exe launcher's own idea of the default interpreter, read
        #    directly from its .ini files. This is the last resort that still
        #    yields a REAL python rather than the Store stub: sys.executable is
        #    a Store alias whenever JARVIS was itself started through the
        #    WindowsApps shim, and writing that into the wrapper is precisely
        #    how the alias ends up baked into the login command.
        candidates.extend(_py_ini_candidates())
        for c in candidates:
            if c.exists() and not _is_store_alias(c):
                return str(c)
        # Every candidate was missing or a Store alias: fall back to the running
        # interpreter rather than writing a registration known to fail, and let
        # validate() report the problem. NOTE: this return is deliberately OUTSIDE
        # the loop above. Indented inside it, it fired on the first iteration, so
        # the function ignored its whole candidate list and returned sys.executable
        # every time - which is what leaked the WindowsApps path into the wrapper.
        return sys.executable


def _py_ini_candidates() -> list:
    """Interpreters named by the py.exe launcher config, if it exists.

    ``py.ini`` (per-user, under %LOCALAPPDATA%) and the system-wide copy under
    %SystemRoot% both map a version tag to a real interpreter path. The user file
    wins, matching py.exe's own precedence. Parsing them is read-only and cannot
    raise into the caller.
    """
    out = []
    seen = set()
    for ini in (
        Path(os.environ.get("LOCALAPPDATA", "")) / "py.ini",
        Path(os.environ.get("SystemRoot", r"C:\Windows")) / "py.ini",
    ):
        try:
            text = ini.read_text(encoding="utf-8-sig", errors="replace")
        except Exception:
            continue
        for line in text.splitlines():
            if "=" not in line or line.lstrip().startswith(("#", ";")):
                continue
            key, _, value = line.partition("=")
            # Only the [defaults] section carries executable paths; other keys
            # there are plain strings like python3=3.12 and must be skipped.
            value = value.strip().strip('"')
            if not value.lower().endswith("python.exe"):
                continue
            exe = Path(value)
            for c in (exe.with_name("pythonw.exe"), exe):
                if c not in seen:
                    seen.add(c)
                    out.append(c)
    return out

def _console_interpreter() -> str:
    """The console (python.exe) twin of find_interpreter().

    Used only for the tiny bookkeeping call that records the login exit code.
    That call redirects its own output to nul, so using pythonw.exe there would
    hide any failure and the boot record would silently never update; python.exe
    runs it visibly (for a fraction of a second) and reports errors honestly.

    Never returns a Microsoft Store alias. find_interpreter() can fall back to
    sys.executable, and that is a WindowsApps alias whenever JARVIS itself was
    started through the Store shim - writing it into the wrapper is exactly the
    failure this module is supposed to prevent. A relative bare "python" is the
    safe last resort: the wrapper cd's to the project first and cmd resolves it
    from PATH, so it cannot hard-code a path that is known to break at login.
    """
    exe = Path(find_interpreter())
    if _is_store_alias(exe):
        # A Store alias is unusable for this call AND unresolvable as a bare
        # "python" (where.exe python returns nothing on a machine whose only
        # python is the Store one). Returning "python" here would write a command
        # that silently never runs at login - the exact failure this module
        # exists to prevent. Returning an EMPTY string instead lets the wrapper
        # skip the bookkeeping call entirely: losing one exit-code record is a
        # far smaller cost than a login command that cannot execute.
        return ""
    if exe.name.lower() == "pythonw.exe":
        console = exe.with_name("python.exe")
        if console.exists():
            return str(console)
    return str(exe)

        # ── Windows login wrapper ─────────────────────────────

def _write_windows_wrapper() -> Path:
    """Generate the .cmd a login should run, and return its path.

    The Run key cannot express a working directory, and a login launch has no
    console to show a failure in. So the wrapper exists to do two things:

      1. cd to the project (login CWD is System32), and
      2. hand off to launch_jarvis.cmd, then record the exit code so health()
         can tell a working login launch from a crash.

    The record is written by calling this module back (--record-exit N) rather
    than by an inline PowerShell one-liner. An earlier version embedded a
    multi-line PowerShell command in the .cmd, which cannot work: cmd.exe does
    not continue a quoted argument across lines, so every line after the first
    was parsed as a batch command and the wrapper died with "'$r' is not
    recognized as an internal or external command". Delegating to Python removes
    all batch/PowerShell quoting problems and keeps JSON encoding in one place.
    """
    path = wrapper_path()
    launcher = launcher_path()
    boot_record_path().parent.mkdir(parents=True, exist_ok=True)
    # Deliberately python.exe (with a console), NOT pythonw.exe: this call runs
    # with >nul 2>&1, so a pythonw failure would be completely invisible and the
    # boot record would silently never be written. It is a sub-second call, so a
    # hidden console is not a concern here.
    interpreter = _console_interpreter()

    lines = [
        "@echo off",
        "REM Generated by core/autostart.py - safe to delete; recreated on enable.",
        'cd /d "%~dp0"',
        "REM This wrapper never writes to the launcher's log file - that collision",
        "REM is what produced 'The process cannot access the file' on every login.",
        'call "LAUNCHER" %*'.replace("LAUNCHER", str(launcher)),
        'set "JARVIS_LAST_EXIT=%ERRORLEVEL%"',
        "REM Record the outcome for health(). This must not mask the launcher's own",
        "REM exit code, so it is deliberately the second-to-last thing we do.",
    ]
    if interpreter:
        lines.append(
            '"INTERP" -m core.autostart --record-exit %JARVIS_LAST_EXIT% >nul 2>&1'
            .replace("INTERP", interpreter)
        )
    else:
        # No interpreter could be resolved for the bookkeeping call. Omitting it
        # is deliberate: health() then reports "registered but has not run yet"
        # instead of the wrapper failing on a command that cannot execute. A
        # missing exit-code record is cosmetic; a broken login command is not.
        lines.append(
            "REM No usable python.exe for the exit-code record - skipping it."
        )
    lines += [
        "exit /b %JARVIS_LAST_EXIT%",
        "",
    ]
    path.write_text("\r\n".join(lines), encoding="utf-8")
    return path


def _write_windows_vbs() -> Path:
    """The silent launcher the Scheduled Task runs."""
    path = vbs_path()
    wrapper = wrapper_path()
    lines = [
        "' filepath: launch_jarvis_silent.vbs",
        "' Generated by core/autostart.py - safe to delete; recreated on enable.",
        "' Runs the JARVIS login wrapper with no visible window.",
        "Option Explicit",
        "Dim shell, cmd, here",
        'Set shell = CreateObject("WScript.Shell")',
        # Resolve from the script's OWN location rather than baking in an
        # absolute path. A generated file that hardcodes a folder goes stale the
        # moment the project is moved or copied - which is exactly what happened:
        # the checked-in copies pointed at an old Downloads tree, so a login
        # launch ran a different copy of the app than the one being edited.
        "here = Left(WScript.ScriptFullName, InStrRev(WScript.ScriptFullName, \"\\\"))",
        "shell.CurrentDirectory = Left(here, Len(here) - 1)",
        # VBScript escapes a literal double-quote by DOUBLING it. The command
        # path must be quoted because shell.Run re-parses it, so the VBScript
        # source needs a quote, the path, and a closing quote - which is written
        # as three quotes on each side (the outer pair is the string delimiter).
        # The previous single leading quote made the file fail to compile with
        # "Expected end of statement" (800A0401) before it ever ran.
        'cmd = """" & here & "' + wrapper.name + '"""',
        "' 0 = hidden window, False = do not wait for the process to exit.",
        "shell.Run cmd, 0, False",
        "Set shell = Nothing",
        "",
    ]
    path.write_text("\r\n".join(lines), encoding="utf-8")
    return path


def is_enabled() -> bool:
    """True when auto-start is actually registered for this user.

    Never raises: this is called while the HUD is opening, and a probe failure
    must not stop the window from appearing.
    """
    try:
        if _IS_WINDOWS:
            return _windows_task_exists()
        if _OS == "Darwin":
            return (Path.home() / "Library" / "LaunchAgents" / _MAC_PLIST).exists()
        return (Path.home() / ".config" / "autostart" / _LINUX_DESKTOP).exists()
    except subprocess.TimeoutExpired:
        # PowerShell hung. We cannot prove the task exists, so report False rather
        # than blocking the UI - but say so, because a silent False looks like a
        # disabled toggle and would be misleading.
        print("[autostart] Task Scheduler probe timed out; treating as not registered.")
        return False
    except subprocess.TimeoutExpired:
        # The probe hung (see _ps_run). Report False rather than blocking the HUD,
        # but say so: a silent False renders as a disabled toggle and would be
        # misleading when the task may well be registered.
        print("[autostart] Task Scheduler probe timed out; treating as not registered.")
        return False
    except Exception:
        return False


def _ps_run(script: str) -> subprocess.CompletedProcess:
    """Run a PowerShell snippet with no console flash and decoded output.

    PowerShell is used (rather than schtasks.exe) for registration because a
    per-user logon task must be created through the Task Scheduler COM API:
    `schtasks /SC ONLOGON` is refused with "Access is denied" for a standard
    user, while the COM API and Register-ScheduledTask both succeed unelevated
    for the current user - which is the whole point of not needing admin.
    """
    kwargs = {}
    if _IS_WINDOWS:
        kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
    # Use the absolute path: PATH at login (and in some HUD-launched contexts)
    # may not include System32\WindowsPowerShell, which is exactly the kind of
    # thing that makes a launch fail silently.
    ps = os.path.join(
        os.environ.get("SystemRoot", r"C:\Windows"),
        "System32", "WindowsPowerShell", "v1.0", "powershell.exe",
    )
    if not os.path.exists(ps):
        ps = "powershell.exe"
    return subprocess.run(
        [ps, "-NoProfile", "-NonInteractive",
         "-ExecutionPolicy", "Bypass", "-Command", script],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        # A timeout is essential, not defensive. This runs on the Qt thread while
        # the HUD is opening, so a PowerShell that never exits (nested inside an
        # existing PowerShell session, a policy prompt, a wedged WMI provider)
        # freezes the whole window with no way out but Ctrl+C. Callers treat a
        # timeout as "not registered", which is the honest reading: we could not
        # prove it exists.
        timeout=20,
        **kwargs,
    )

def _windows_task_exists() -> bool:
    r = _ps_run(
        "if (Get-ScheduledTask -TaskName '%s' -ErrorAction SilentlyContinue) "
        "{ exit 0 } else { exit 1 }" % _WIN_TASK_NAME
    )
    return r.returncode == 0

def _enable_windows() -> Result:
    # Packaged Neo has no source launcher or Python interpreter beside the app.
    # Register the installed executable directly so setup and the Settings
    # switch use the same per-user logon task.
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable).resolve()
        quoted_exe = str(exe).replace("'", "''")
        quoted_dir = str(exe.parent).replace("'", "''")
        script = (
            "$ErrorActionPreference='Stop';"
            "$a = New-ScheduledTaskAction -Execute '%s' -WorkingDirectory '%s';"
            "$t = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME;"
            "$s = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries "
            "-DontStopIfGoingOnBatteries -StartWhenAvailable "
            "-MultipleInstances IgnoreNew;"
            "$p = New-ScheduledTaskPrincipal -UserId \"$env:USERDOMAIN\\$env:USERNAME\" "
            "-LogonType Interactive -RunLevel Limited;"
            "Register-ScheduledTask -TaskName '%s' -Action $a -Trigger $t "
            "-Settings $s -Principal $p -Force | Out-Null;"
            "Write-Output 'OK'"
        ) % (quoted_exe, quoted_dir, _WIN_TASK_NAME)
        create = _ps_run(script)
        enabled = create.returncode == 0 and "OK" in (create.stdout or "") and is_enabled()
        return Result(
            enabled, enabled,
            "Auto-start enabled (Neo at Windows sign-in)." if enabled
            else "Auto-start could not be registered with Task Scheduler.",
            detail="Task '%s' launches %s." % (_WIN_TASK_NAME, exe),
            warnings=[] if enabled else [
                (create.stderr or create.stdout or "Task Scheduler did not confirm the task.").strip()
            ],
        )

    warnings = []
    interpreter = find_interpreter()
    if _is_store_alias(interpreter):
        warnings.append(
            "Only a Microsoft Store Python alias was found, so auto-start may not "
            "run at login. Install Python from python.org (or create a .venv) to "
            "fix this."
        )

    wrapper = _write_windows_wrapper()
    vbs = _write_windows_vbs()

    # A logon trigger that runs in the CURRENT user's session with normal rights,
    # created via the Task Scheduler COM API so no elevation is required. The
    # action is wscript.exe running our hidden .vbs, so no console ever flashes.
    script = (
        "$ErrorActionPreference='Stop';"
        "$a = New-ScheduledTaskAction -Execute 'wscript.exe' -Argument '\"%s\"';"
        "$t = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME;"
        "$s = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries "
        "-DontStopIfGoingOnBatteries -StartWhenAvailable "
        "-MultipleInstances IgnoreNew;"
        "$p = New-ScheduledTaskPrincipal -UserId \"$env:USERDOMAIN\\$env:USERNAME\" "
        "-LogonType Interactive -RunLevel Limited;"
        "Register-ScheduledTask -TaskName '%s' -Action $a -Trigger $t -Settings $s "
        "-Principal $p -Force | Out-Null;"
        "Write-Output 'OK'"
    ) % (vbs, _WIN_TASK_NAME)

    create = _ps_run(script)
    if create.returncode != 0 or "OK" not in (create.stdout or ""):
        detail = (create.stderr or create.stdout or "").strip()
        # Fall back to schtasks, which works when the user does have admin rights.
        fallback = _schtasks_create(vbs)
        if fallback.returncode != 0:
            return Result(
                False, is_enabled(),
                "Auto-start could not be registered with Task Scheduler.",
                detail=detail or (
                    "PowerShell and schtasks both failed. schtasks said: %s"
                    % ((fallback.stderr or fallback.stdout or "").strip() or "error")
                ),
                warnings=warnings,
            )

    enabled = is_enabled()
    return Result(
        enabled,
        enabled,
        "Auto-start enabled (Task Scheduler, at logon)." if enabled
        else "Auto-start was written but could not be read back.",
        detail="Task '%s' runs %s at logon via %s." % (_WIN_TASK_NAME, vbs.name, wrapper.name),
        warnings=warnings,
    )

def _schtasks_create(vbs: Path) -> subprocess.CompletedProcess:
    """Admin-only fallback: create the logon task with schtasks.exe."""
    return _ps_run(
        "schtasks /Create /TN '%s' /TR '\"wscript.exe \\\"%s\\\"' /SC ONLOGON "
        "/RL LIMITED /F" % (_WIN_TASK_NAME, vbs)
    )

def _disable_windows() -> Result:
    warnings = []
    if _windows_task_exists():
        delete = _ps_run(
            "Unregister-ScheduledTask -TaskName '%s' -Confirm:$false"
            % _WIN_TASK_NAME
        )
        if delete.returncode != 0:
            warnings.append(
                "Could not delete the scheduled task: %s"
                % ((delete.stderr or delete.stdout or "").strip() or delete.returncode)
            )
    # Remove the generated launchers too: they are ours, and leaving them behind
    # would let a stale entry outlive the toggle.
    for generated in (vbs_path(), wrapper_path()):
        try:
            generated.unlink(missing_ok=True)
        except Exception as e:
            warnings.append("Could not remove %s: %s" % (generated.name, e))
    return Result(True, is_enabled(), "Auto-start disabled.", warnings=warnings)


def _enable_macos() -> Result:
    plist_dir = Path.home() / "Library" / "LaunchAgents"
    plist_dir.mkdir(parents=True, exist_ok=True)
    plist = plist_dir / _MAC_PLIST
    plist.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
        '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
        '<plist version="1.0"><dict>\n'
        ' <key>Label</key><string>%s</string>\n' % _MAC_LABEL +
        ' <key>ProgramArguments</key><array>\n'
        '    <string>%s</string>\n' % find_interpreter() +
        '    <string>%s</string>\n' % entry_point() +
        ' </array>\n'
        ' <key>RunAtLoad</key><true/>\n'
        '</dict></plist>\n',
        encoding="utf-8",
    )
    return Result(True, is_enabled(), "Auto-start enabled.", detail="LaunchAgent: %s" % plist)


def _disable_macos() -> Result:
    (Path.home() / "Library" / "LaunchAgents" / _MAC_PLIST).unlink(missing_ok=True)
    return Result(True, is_enabled(), "Auto-start disabled.")


def _enable_linux() -> Result:
    desk_dir = Path.home() / ".config" / "autostart"
    desk_dir.mkdir(parents=True, exist_ok=True)
    desk = desk_dir / _LINUX_DESKTOP
    desk.write_text(
        "[Desktop Entry]\n"
        "Name=JARVIS\n"
        "Exec=%s %s\n" % (find_interpreter(), entry_point()) +
        "Type=Application\nTerminal=false\n"
        "X-GNOME-Autostart-enabled=true\n",
        encoding="utf-8",
    )
    return Result(True, is_enabled(), "Auto-start enabled.", detail="Desktop entry: %s" % desk)


def _disable_linux() -> Result:
    (Path.home() / ".config" / "autostart" / _LINUX_DESKTOP).unlink(missing_ok=True)
    return Result(True, is_enabled(), "Auto-start disabled.")


def set_enabled(enabled: bool) -> Result:
    """Register or remove auto-start. Never raises.

    Returns a Result whose ``enabled`` is the state read back from the OS, not
    the state intended, so a silently ignored write (locked-down policy, a
    read-only registry) is reported as a failure instead of a success.
    """
    try:
        if _IS_WINDOWS:
            return _enable_windows() if enabled else _disable_windows()
        if _OS == "Darwin":
            return _enable_macos() if enabled else _disable_macos()
        return _enable_linux() if enabled else _disable_linux()
    except Exception as e:
        return Result(False, is_enabled(), "Auto-start could not be changed: %s" % e)


def toggle() -> Result:
    """Flip the current state. Convenience for a UI that only sends 'toggle'."""
    return set_enabled(not is_enabled())


# ── Health ────────────────────────────

def read_boot_record() -> dict:
    """Contents of the login boot record, or an empty dict if unreadable.

    Read as utf-8-sig because the record is written by PowerShell, whose UTF-8
    encoder emits a byte order mark. Plain utf-8 decoding leaves that BOM in the
    string, json.loads rejects it, and the failure is silent: the record reads as
    empty and health() reports has-not-run-yet forever.
    """
    try:
        return json.loads(boot_record_path().read_text(encoding="utf-8-sig"))
    except Exception:
        return {}


def health(enabled: bool | "None" = None) -> Result:
    """Did the last login launch actually work?

    Registration alone says nothing about whether the assistant survives login,
    which is exactly how the previous system could show an "on" toggle while
    crashing on every boot. This reads the record the login wrapper writes.

    `enabled` lets a caller that has already probed registration hand the answer
    in. Without it, status() ran _windows_task_exists() three times in one call -
    each a full PowerShell start (~2.5s measured), all on the Qt thread while the
    HUD was opening.
    """
    if enabled is None:
        enabled = is_enabled()
    if not enabled:
        return Result(True, False, "Auto-start is off.", detail="Nothing to verify.")

    record = read_boot_record()
    if not record or not record.get("attempts"):
        return Result(
            True, True,
            "Auto-start is registered but has not run yet.",
            detail="It will be verified the next time you log in.",
        )

    when = record.get("last_attempt") or "an unknown time"
    code = record.get("last_exit_code")
    if record.get("last_success"):
        # Exit code 2 means a logon found JARVIS already running - a healthy
        # no-op, not a crash, so it must read as success rather than a failure.
        if code == 2:
            return Result(True, True, "Auto-start is working.",
                          detail="The last launch found JARVIS already running at %s." % when)
        return Result(True, True, "Auto-start is working.",
                      detail="Last login launch succeeded at %s." % when)
    return Result(
        False, True,
        "Auto-start is registered, but the last launch failed (exit code %s)."
        % record.get("last_exit_code"),
        detail="Last attempt: %s. See logs/autostart.log for the reason." % when,
        warnings=["The assistant crashed the last time it started at login."],
    )


def validate(enabled: bool | "None" = None) -> list:
    """Pre-flight checks before registering, so enabling cannot silently fail.

    Returns a list of warning strings; empty means everything looks right. These
    are warnings, not blockers - refusing to register because an optional package
    is missing is how the old system ended up never launching at all.

    `enabled` is accepted for call-site symmetry with health(); this check is
    on-disk only and does not probe Task Scheduler.
    """
    warnings = []
    if not entry_point().is_file():
        warnings.append("main.py was not found at %s." % entry_point())
    launcher = launcher_path()
    if launcher.suffix == ".cmd" and not launcher.is_file():
        warnings.append(
            "Launcher %s is missing, so a login launch loses diagnostics and the "
            "single-instance lock." % launcher.name
        )
    if _IS_WINDOWS and _is_store_alias(find_interpreter()):
        warnings.append(
            "No real pythonw.exe found - only a Microsoft Store alias, which "
            "usually cannot run at login."
        )
    return warnings


def status() -> dict:
    """Everything a UI needs in one call.

    Exactly ONE registration probe: it used to call is_enabled() here and twice
    more through health() and validate(), so a single read of the settings sheet
    started PowerShell three times.
    """
    enabled = is_enabled()
    h = health(enabled)
    return {
        "enabled": enabled,
        "healthy": h.ok,
        "platform": _OS,
        "message": h.message,
        "detail": h.detail,
        "warnings": (h.warnings or []) + validate(enabled=enabled),
        "interpreter": find_interpreter(),
        "boot_record": read_boot_record(),
    }


def _write_boot_record(record: dict) -> None:
    """Atomically persist the boot record, swallowing all errors.

    Bookkeeping must never affect startup, so every failure here is ignored. The
    write is temp-file-then-replace so a reader never sees a half-written record.
    """
    try:
        path = boot_record_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(record, indent=2), encoding="utf-8")
        os.replace(tmp, path)
    except Exception:
        pass


def record_startup_success() -> None:
    """Called by main.py once the app is genuinely up.

    The wrapper can only see the launcher's exit code, which is 0 for a clean
    shutdown too. This marks the sharper fact: the app reached a running state.
    """
    # Stamp the single-instance lock with THIS process's PID so a later launch
    # can tell a live JARVIS from a lock left behind by a crash or Task Manager
    # kill. Without it a stale lock would block auto-start forever.
    try:
        lock_pid = launcher_path().parent / "jarvis.lock" / "pid.txt"
        if lock_pid.parent.is_dir():
            lock_pid.write_text(str(os.getpid()), encoding="utf-8")
    except Exception:
        pass          # the lock is a convenience; never let it affect startup
    record = read_boot_record()
    record["last_attempt"] = record.get("last_attempt") or datetime.now().isoformat()
    record["last_success"] = True
    record["last_exit_code"] = 0
    record["reached_running_state"] = datetime.now().isoformat()
    record["python"] = sys.executable
    _write_boot_record(record)


def record_exit(code: int) -> None:
    """Record the launcher's exit code for this login attempt.

    Called by the generated Windows wrapper as ``--record-exit N`` once
    ``launch_jarvis.cmd`` has finished. This is the signal health() reads: a
    non-zero code here means the assistant started at login and then died.

    Exit code 2 is special-cased: it is the single-instance lock reporting that
    JARVIS was already running, which is a healthy logon, not a failure.
    """
    code = int(code)
    record = read_boot_record()
    record["attempts"] = int(record.get("attempts") or 0) + 1
    record["last_exit_code"] = code
    record["last_attempt"] = datetime.now().isoformat()
    # Exit code 2 is launch_jarvis.cmd's "already running" (the single-instance
    # lock caught a second launch). Finding JARVIS already up at logon is a
    # success, not a crash - marking it failed would raise a false health alarm.
    record["last_success"] = code in (0, 2)
    record["already_running"] = (code == 2)
    record["python"] = find_interpreter()
    _write_boot_record(record)


def _main(argv) -> int:
    """CLI used by the login wrapper and for manual control.

        python -m core.autostart                 # full status (JSON)
        python -m core.autostart on|off          # register / remove
        python -m core.autostart check           # health only
        python -m core.autostart --record-exit N # used by the login wrapper
    """
    argv = list(argv)
    if argv and argv[0] == "--record-exit":
        try:
            record_exit(int(argv[1]) if len(argv) > 1 else 0)
        except (ValueError, IndexError):
            record_exit(-1)
        return 0

    action = argv[0] if argv else "status"
    if action == "on":
        result = set_enabled(True)
    elif action == "off":
        result = set_enabled(False)
    elif action == "check":
        result = health()
    else:
        print(json.dumps(status(), indent=2))
        return 0
    print(json.dumps(result.as_dict(), indent=2))
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))
