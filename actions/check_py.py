"""
check_py.py — JARVIS runs the project's Python health checker and reports.

This wraps the existing standalone CLI at scripts/check_py.py (syntax, imports,
size, orphans, missing docstrings, TODO/FIXME, and the docstring-quote bug this
project has hit repeatedly). It is run as a SUBPROCESS rather than imported:

  - check_py's import test imports every module in the project. Doing that in
    JARVIS's own process would pollute sys.path, execute module-level code, and
    could destabilise the running assistant. A subprocess is isolated.
  - A non-zero exit code (a syntax/import failure) is a normal, reportable
    result here - not an error for this action.

The full report is shown in the HUD content panel; a short summary is returned
so the voice reply stays brief.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Optional

_BASE = Path(__file__).resolve().parent.parent
_CHECKER = _BASE / "scripts" / "check_py.py"

# A full-project scan with import tests takes a few seconds; allow generous
# headroom without letting a stuck checker hang the assistant forever.
_TIMEOUT_S = 180


def _summarize(report: str) -> str:
    """Pull the headline counts out of check_py's text report."""
    wanted = {
        "files scanned": "files",
        "syntax errors": "syntax errors",
        "import errors": "import errors",
    }
    found: dict[str, str] = {}
    for line in report.splitlines():
        if ":" not in line:
            continue
        label, _, value = line.partition(":")
        key = label.strip().lower()
        if key in wanted:
            found[wanted[key]] = value.strip()

    if not found:
        return "report ready"

    parts = []
    if "files" in found:
        parts.append(f"{found['files']} files scanned")
    syn = found.get("syntax errors", "0")
    imp = found.get("import errors", "0")
    if syn not in ("0", "") or imp not in ("0", ""):
        parts.append(f"{syn} syntax / {imp} import errors")
    else:
        parts.append("no syntax or import errors")
    return ", ".join(parts)


def check_py(
    parameters=None,
    response=None,
    player=None,
    session_memory=None,
) -> str:
    """Run scripts/check_py.py and surface its report.

    parameters:
        target (str, optional): a file or directory to limit the check to
                                (e.g. 'actions' or 'actions/open_app.py').
                                Omit for a full-project scan.
        strict (bool, optional): also flag TODO/FIXME/docstring issues.

    Returns a short spoken-friendly summary. Never raises.
    """
    params = parameters or {}
    target = (params.get("target") or "").strip()
    strict = bool(params.get("strict", False))

    if not _CHECKER.exists():
        return "I could not find scripts/check_py.py, so there is no Python check report to run."

    cmd = [sys.executable, str(_CHECKER)]
    if target:
        cmd.append(target)
    if strict:
        cmd.append("--strict")

    if player:
        try:
            player.write_log(f"[check_py] running{' on ' + target if target else ''}")
        except Exception:
            pass

    try:
        proc = subprocess.run(
            cmd,
            cwd=str(_BASE),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired:
        print(f"[check_py] timed out after {_TIMEOUT_S}s")
        return f"The Python check did not finish within {_TIMEOUT_S} seconds."
    except Exception as e:
        print(f"[check_py] failed to run: {e}")
        return f"I could not run the Python check: {e}"

    report = (proc.stdout or "").strip()
    stderr = (proc.stderr or "").strip()

    # A non-zero exit here just means the checker FOUND something (syntax/import
    # failure, or --strict issues). That is a valid report, not a tool error.
    if not report:
        report = stderr or "(the checker produced no output)"

    if stderr and stderr not in report:
        report += f"\n\nstderr:\n{stderr}"

    print(f"[check_py] exit={proc.returncode}  {len(report):,} chars of report")

    # Show the whole report in the HUD panel.
    if player and hasattr(player, "show_content"):
        title = "Python Check"
        if target:
            title += f": {target}"
        if proc.returncode != 0:
            title += " (issues found)"
        try:
            player.show_content(title, report)
        except Exception as e:
            print(f"[check_py] report display skipped: {e}")

    if player:
        try:
            player.write_log(f"Jarvis: Python check done. {_summarize(report)}")
        except Exception:
            pass

    status = "clean" if proc.returncode == 0 else "issues found"
    scope = f" for {target}" if target else " across the project"
    return f"Python check complete{scope} - {status}. {_summarize(report)}. Full report is on screen."


if __name__ == "__main__":
    print("[TEST] check_py.py")
    print(check_py({"target": "actions/identify_component.py"}))
