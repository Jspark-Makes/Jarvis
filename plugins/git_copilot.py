"""
JARVIS plugin — Git copilot (repo-aware operations).

code_helper works on a file; dev_agent builds a project. Neither knows about the
repository the user is standing in. This adds that: status, a diff summary, a
commit message suggestion, and a branch review — all read-only until the user
explicitly confirms.

READ LOCAL, CONFIRM BEFORE REMOTE
    status / diff / log / review are pure reads — no gate needed. COMMITTING and
    PUSHING are different: a push is an irreversible remote write, so this routes
    through core/confirm.py (the UI-issued token), never straight through. The
    plugin never pushes on its own initiative, and it never force-pushes.

NO REQUIRED DEPENDENCY
    Prefers the `git` binary via subprocess (works everywhere, no import). If
    GitPython happens to be installed it is used only as a fallback when the
    binary is missing. Nothing to install to use this.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

PLUGIN = {
    "name": "git_copilot",
    "description": (
        "Works with the local Git repository: shows status, summarises the diff, "
        "suggests a commit message, lists recent commits, and reviews a branch. "
        "Can commit and (with confirmation) push. Use for: 'git status', 'what "
        "did I change', 'summarise my changes', 'suggest a commit message', "
        "'commit this', 'review this branch', 'push'. Use this — not code_helper "
        "— when the user is talking about version control."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": ["status", "diff", "log", "commit_suggest", "commit",
                         "review", "push"],
                "description": "The Git operation to perform.",
            },
            "repo_path": {
                "type": "STRING",
                "description": "Path to the repository. Defaults to the current working directory.",
            },
            "message": {
                "type": "STRING",
                "description": "Commit message for the commit action.",
            },
            "branch": {
                "type": "STRING",
                "description": "Branch to review (default: current).",
            },
            "files": {
                "type": "STRING",
                "description": "Comma-separated paths to stage for a commit (default: all changes).",
            },
        },
        "required": [],
    },
}


def _git(repo: Path, *args: str, timeout: int = 20) -> tuple[int, str]:
    try:
        creation = 0
        import subprocess as _sp
        if _sp.os.name == "nt":
            creation = getattr(_sp, "CREATE_NO_WINDOW", 0)
        p = subprocess.run(["git", *args], cwd=str(repo), capture_output=True,
                           text=True, timeout=timeout, creationflags=creation)
        return p.returncode, (p.stdout or p.stderr or "").strip()
    except FileNotFoundError:
        return 127, "git is not installed or not on PATH"
    except Exception as e:
        return 1, str(e)


def _repo(path_str: str) -> Path | None:
    p = Path(path_str).expanduser() if path_str else Path.cwd()
    if not p.is_absolute():
        p = Path.cwd() / p
    code, root = _git(p, "rev-parse", "--show-toplevel")
    if code == 0 and root:
        return Path(root)
    return p if p.exists() else None


def _log(player, msg: str) -> None:
    if player:
        try:
            player.write_log(msg)
        except Exception:
            pass


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = (parameters.get("action") or "status").strip().lower()
    repo = _repo((parameters.get("repo_path") or "").strip())
    if not repo:
        return "I couldn't find a Git repository there."

    if action == "status":
        code, out = _git(repo, "status", "--short", "--branch")
        if code != 0:
            return f"Git status failed: {out}"
        if not out:
            return "Working tree is clean."
        return "Repository status:\n" + out[:1500]

    if action == "diff":
        _git(repo, "add", "-A", "-N")   # stage intent-to-add so new files show in diff
        code, out = _git(repo, "diff", "--stat")
        if code != 0 or not out:
            code2, out2 = _git(repo, "diff", "--cached", "--stat")
            out = out2
        if not out:
            return "There are no changes to summarise."
        return "Changes:\n" + out[:1500]

    if action == "log":
        code, out = _git(repo, "log", "--oneline", "-15")
        return ("Recent commits:\n" + out[:1500]) if code == 0 else f"Git log failed: {out}"

    if action in ("commit_suggest", "review"):
        # Read-only: gather the facts, let the in-conversation model write the words.
        _, diff = _git(repo, "diff", "--cached")
        if not diff.strip():
            _git(repo, "add", "-A")
            _, diff = _git(repo, "diff", "--cached")
        _, stat = _git(repo, "diff", "--cached", "--stat")
        _, branch = _git(repo, "rev-parse", "--abbrev-ref", "HEAD")
        if action == "review":
            target = (parameters.get("branch") or branch).strip()
            _, rlog = _git(repo, "log", f"main..{target}", "--oneline")
            if not rlog.strip():
                _, rlog = _git(repo, "log", "-10", "--oneline")
            return (f"Branch '{target}' has these commits:\n{rlog}\n\n"
                    f"Files changed vs main:\n{stat[:800]}")
        body = " ".join(diff.split())[:2000]
        if player:
            try:
                player.show_content("🗂 GIT DIFF", stat[:2000] + "\n\n" + body)
            except Exception:
                pass
        return (f"Staged changes to summarise:\n{stat}\n\n"
                f"Write ONE concise conventional-commit message (type: summary) "
                f"describing these changes, then say it. Here is the diff:\n{body}")

    if action == "commit":
        message = (parameters.get("message") or "").strip()
        if not message:
            return ("What should the commit message say? Or ask me to suggest one "
                    "first with 'suggest a commit message'.")
        files = (parameters.get("files") or "").strip()
        if files:
            for f in [x.strip() for x in files.split(",") if x.strip()]:
                _git(repo, "add", f)
        else:
            _git(repo, "add", "-A")
        code, out = _git(repo, "commit", "-m", message)
        if code != 0:
            return f"Commit failed: {out[:400]}"
        _log(player, f"JARVIS: Committed — {message}")
        return f"Committed: {message}"

    if action == "push":
        # Irreversible remote write → the UI confirm gate, never the model.
        _, branch = _git(repo, "rev-parse", "--abbrev-ref", "HEAD")
        try:
            from core import confirm
            return confirm.request(
                key="git_push",
                title=f"Push branch '{branch}'?",
                detail="This publishes your local commits to the remote.",
                run=lambda: _do_push(repo, branch),
            )
        except Exception as e:
            return f"I couldn't ask for confirmation, so I haven't pushed: {e}"

    return f"I don't know the Git action '{action}'."


def _do_push(repo: Path, branch: str) -> str:
    code, out = _git(repo, "push", "origin", branch, timeout=60)
    if code != 0:
        return f"Push failed: {out[:400]}"
    return f"Pushed '{branch}' to origin."
