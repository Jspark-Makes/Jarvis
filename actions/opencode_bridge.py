"""Run an explicit coding request with the OpenCode CLI."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

_BASE_DIR = Path(__file__).resolve().parent.parent
_TIMEOUT_SECONDS = 300
_MAX_PROMPT_LENGTH = 20_000
_MAX_DIAGNOSTIC_LENGTH = 1_000


def _response_text(stdout: str) -> str:
    """Extract text events from OpenCode's JSON-lines output."""
    texts = []
    saw_json = False
    for line in stdout.splitlines():
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        saw_json = True
        if not isinstance(event, dict) or event.get("type") != "text":
            continue
        part = event.get("part")
        if isinstance(part, dict) and isinstance(part.get("text"), str):
            texts.append(part["text"])
    if texts:
        return "\n".join(text for text in texts if text).strip()
    return "" if saw_json else stdout.strip()


def opencode_run(
    parameters=None,
    response=None,
    player=None,
    session_memory=None,
) -> str:
    """Run OpenCode non-interactively in the requested working directory.

    OpenCode's run command can edit files and execute commands. The tool is
    therefore hard-gated by core.permissions and must only be called after the
    user approves the confirmation prompt.
    """
    params = parameters or {}
    prompt = params.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        return "Tell me what coding task to give OpenCode."
    prompt = prompt.strip()
    if len(prompt) > _MAX_PROMPT_LENGTH:
        return f"The OpenCode prompt is too long (maximum {_MAX_PROMPT_LENGTH} characters)."

    raw_dir = params.get("dir")
    if raw_dir is not None and not isinstance(raw_dir, str):
        return "The OpenCode working directory must be a path."
    work_dir = Path(raw_dir).expanduser() if raw_dir else _BASE_DIR
    if not work_dir.is_absolute():
        work_dir = _BASE_DIR / work_dir
    try:
        work_dir = work_dir.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        return f"OpenCode working directory is unavailable: {exc}"
    if not work_dir.is_dir():
        return f"OpenCode working directory is not a directory: {work_dir}"

    executable = shutil.which("opencode")
    if not executable:
        return "OpenCode is not installed or is not available on PATH."

    try:
        result = subprocess.run(
            [executable, "run", prompt, "--format", "json", "-q"],
            cwd=str(work_dir),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return f"OpenCode timed out after {_TIMEOUT_SECONDS} seconds."
    except OSError as exc:
        return f"Could not start OpenCode: {exc}"

    if result.returncode != 0:
        diagnostic = (result.stderr or result.stdout or "").strip()
        if len(diagnostic) > _MAX_DIAGNOSTIC_LENGTH:
            diagnostic = diagnostic[:_MAX_DIAGNOSTIC_LENGTH] + "…"
        detail = f" Output: {diagnostic}" if diagnostic else ""
        return f"OpenCode failed with exit code {result.returncode}.{detail}"

    output = _response_text(result.stdout or "")
    return output or "OpenCode finished successfully but returned no text."
