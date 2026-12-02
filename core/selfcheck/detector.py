# Read-only problem detection. Never modifies anything.
# Categories: syntax, imports, size, hotspots, stale TODO/FIXME, orphaned modules.
#
# This is deliberately the same logic as scripts/check_py.py, but importable and
# returning structured findings instead of printing, so the assistant (and the
# nightly mind scan) can consume it. Keeping one copy is preferable; this one is
# the runtime copy and check_py.py is the standalone CLI.
from __future__ import annotations

import ast
import io
import importlib
import json
import re
import sys
import traceback
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import dataclass, field, asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

SKIP_DIRS = {
    "venv", ".venv", ".build-venv", "env", ".env", "__pycache__", ".git", "node_modules",
    "build", "dist", ".pytest_cache", ".mypy_cache", ".ruff_cache",
    "site-packages", "models", "data", "logs", "static", "backups",
    # Source templates can contain deliberate substitution markers such as
    # %(root)s; they are compiled after rendering, not as standalone modules.
    "templates",
}

# Directories whose .py files are scanned for SYNTAX but must never be
# IMPORTED. These are runnable scripts, not library modules: they do their work
# at module level with no `if __name__ == "__main__"` guard, so importing one
# executes it. scripts/test_sandbox_limits.py alone runs a case that is
# literally `while True: pass` and another that is `time.sleep(600)` -- so
# importing it hung the whole scan forever (and with it the mind's tick
# thread, since autonomy._maybe_self_scan calls detect() unguarded against a
# hang). Import-checking an entry-point script is never meaningful anyway:
# nothing imports them, so every one would report as a false orphan.
NO_IMPORT_DIRS = {"scripts", "tools", "tests"}

LARGE_FILE_LINES = 800
HUGE_FILE_LINES = 2000
LONG_FUNCTION_LINES = 300
LONG_CLASS_LINES = 500

# Files that are entry points or are loaded dynamically, so "never imported"
# is not meaningful for them.
NEVER_ORPHAN_STEMS = {"__init__", "__main__", "main", "setup", "conftest"}


@dataclass
class Finding:
    kind: str                 # syntax | import | size | hotspot | todo | orphan
    severity: str             # critical | high | medium | low
    path: str
    line: int = 0
    message: str = ""
    evidence: str = ""
    fix_hint: str = ""        # what kind of fix would address this

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass
class Report:
    findings: list = field(default_factory=list)
    files_scanned: int = 0
    total_lines: int = 0

    def by_severity(self) -> dict:
        out: dict = {}
        for f in self.findings:
            out.setdefault(f.severity, []).append(f)
        return out

    def count(self, severity: str) -> int:
        return sum(1 for f in self.findings if f.severity == severity)


def _walk(root: Path) -> list:
    return sorted(
        p for p in root.rglob("*.py")
        if not any(part in SKIP_DIRS for part in p.parts)
    )


def _rel(p: Path) -> str:
    try:
        return str(p.relative_to(ROOT)).replace("\\", "/")
    except ValueError:
        return str(p)


def module_name(path: Path) -> str | None:
    try:
        rel = path.relative_to(ROOT)
    except ValueError:
        return None
    if rel.name == "__init__.py":
        return ".".join(rel.parent.parts) or None
    return ".".join(rel.with_suffix("").parts)


# ---------- syntax ----------

def _check_syntax(path: Path, rep: Report) -> ast.AST | None:
    try:
        # Python accepts an optional UTF-8 BOM; ast.parse expects it removed.
        src = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        # The scan built its file list, then the file went away -- deleted,
        # renamed, or moved by the user or another process mid-scan. This is
        # normal on a live project (a self-scan runs every few minutes while
        # you work), and it must not kill the scan. Report it as informational
        # and move on to the next file.
        rep.findings.append(Finding(
            kind="syntax", severity="low", path=_rel(path),
            message="file disappeared during the scan (deleted or renamed)",
            fix_hint="no action needed unless this file still exists on disk",
        ))
        return None
    except OSError:
        # Locked by another process, or unreadable. Skip it rather than
        # aborting the whole scan over one file.
        return None
    except UnicodeDecodeError:
        rep.findings.append(Finding(
            kind="syntax", severity="critical", path=_rel(path),
            message="not valid UTF-8",
            fix_hint="re-encode the file as UTF-8",
        ))
        return None
    try:
        return ast.parse(src)
    except SyntaxError as e:
        msg = e.msg or ""
        hint = "general syntax fix"
        if (e.lineno or 0) <= 2 and "unterminated" in msg.lower():
            hint = "restore missing triple-quote on the file header"
        rep.findings.append(Finding(
            kind="syntax", severity="critical", path=_rel(path),
            line=e.lineno or 0,
            message=f"SyntaxError: {msg}",
            evidence=(e.text or "").strip()[:120],
            fix_hint=hint,
        ))
        return None


# ---------- imports ----------

def _check_import(path: Path, rep: Report) -> None:
    mod = module_name(path)
    if mod is None or path.name == "__init__.py":
        return
    # Never import a script that runs work at module level -- see NO_IMPORT_DIRS.
    rel_parts = path.relative_to(ROOT).parts if path.is_relative_to(ROOT) else ()
    if any(part in NO_IMPORT_DIRS for part in rel_parts[:-1]):
        return
    sys.path.insert(0, str(ROOT))
    try:
        if mod in sys.modules:
            importlib.reload(sys.modules[mod])
        else:
            buf_o, buf_e = io.StringIO(), io.StringIO()
            with redirect_stdout(buf_o), redirect_stderr(buf_e):
                importlib.import_module(mod)
    except SyntaxError as e:
        rep.findings.append(Finding(
            kind="import", severity="critical", path=_rel(path),
            line=e.lineno or 0,
            message=f"SyntaxError at import: {e.msg}",
            fix_hint="fix the reported syntax error",
        ))
    except ImportError as e:
        rep.findings.append(Finding(
            kind="import", severity="high", path=_rel(path),
            message=f"ImportError: {e}",
            fix_hint="install the missing package or correct the import path",
        ))
    except SystemExit:
        pass
    except Exception as e:
        tb = traceback.format_exc(limit=4)
        rep.findings.append(Finding(
            kind="import", severity="high", path=_rel(path),
            message=f"{type(e).__name__}: {e}",
            evidence=tb[:600],
            fix_hint="inspect module-level side effects; may need a lazy import",
        ))
    finally:
        if str(ROOT) in sys.path:
            sys.path.remove(str(ROOT))


# ---------- size & hotspots ----------

def _check_size(path: Path, tree: ast.AST, rep: Report) -> None:
    try:
        lines = path.read_text(encoding="utf-8-sig").count("\n") + 1
    except Exception:
        return
    if lines > HUGE_FILE_LINES:
        rep.findings.append(Finding(
            # File length is maintenance advice, not evidence that the app is
            # broken. Keep it informational so self-check does not call it an
            # error.
            kind="size", severity="low", path=_rel(path),
            message=f"{lines} lines (over {HUGE_FILE_LINES})",
            fix_hint="split into modules - the highest-value refactor available",
        ))
    elif lines > LARGE_FILE_LINES:
        rep.findings.append(Finding(
            kind="size", severity="low", path=_rel(path),
            message=f"{lines} lines (over {LARGE_FILE_LINES})",
            fix_hint="consider splitting into two or more modules",
        ))

    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.body:
                length = (node.body[-1].lineno or node.lineno) - node.lineno
                if length > LONG_FUNCTION_LINES:
                    rep.findings.append(Finding(
                        kind="hotspot", severity="low", path=_rel(path),
                        line=node.lineno,
                        message=f"function '{node.name}' is {length} lines",
                        fix_hint="extract helper functions (manual - changes behavior)",
                    ))
        elif isinstance(node, ast.ClassDef):
            if node.body:
                length = (node.body[-1].lineno or node.lineno) - node.lineno
                if length > LONG_CLASS_LINES:
                    rep.findings.append(Finding(
                        kind="hotspot", severity="low", path=_rel(path),
                        line=node.lineno,
                        message=f"class '{node.name}' is {length} lines",
                        fix_hint="split into collaborators (manual - changes behavior)",
                    ))


# ---------- todos ----------

def _check_todos(path: Path, rep: Report) -> None:
    try:
        src = path.read_text(encoding="utf-8")
    except Exception:
        return
    for i, line in enumerate(src.splitlines(), 1):
        for marker in ("TODO", "FIXME", "HACK", "XXX"):
            if re.search(rf"\b{marker}\b", line):
                rep.findings.append(Finding(
                    kind="todo", severity="low", path=_rel(path), line=i,
                    message=f"{marker} marker",
                    evidence=line.strip()[:100],
                    fix_hint="implement, remove, or convert to an issue",
                ))
                break


# ---------- orphans ----------

def collect_imports(files: list) -> set:
    """Every module path referenced anywhere, including dotted names in strings.

    The string harvest matters here: this project resolves tools by name at
    runtime (main.py's _execute_tool, core/plugin_loader.py), so a module named
    only inside a string is live and must not read as an orphan.
    """
    imported: set = set()
    for f in files:
        try:
            tree = ast.parse(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    imported.add(a.name)
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                if mod:
                    imported.add(mod)
                for a in node.names:
                    imported.add(f"{mod}.{a.name}" if mod else a.name)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                val = node.value.strip()
                if val and all(c.isalnum() or c in "._" for c in val):
                    imported.add(val)
                    imported.add(val.split(".")[-1])
    return imported


def _check_orphans(files: list, rep: Report) -> None:
    imported = collect_imports(files)
    for f in files:
        stem = f.stem
        rel = _rel(f).replace("\\", "/")
        if stem in NEVER_ORPHAN_STEMS:
            continue
        # plugins/*.py (except _-prefixed) load by convention via
        # spec_from_file_location; scripts/ and tests/ are entry points run
        # directly. None of these are "orphans" in the meaningful sense.
        if rel.startswith("plugins/") and not stem.startswith("_"):
            continue
        if rel.startswith("scripts/") or rel.startswith("tests/"):
            continue
        mod = module_name(f) or ""
        if stem in imported or mod in imported:
            continue
        rep.findings.append(Finding(
            kind="orphan", severity="low", path=rel,
            message="never imported or referenced by name",
            fix_hint="delete if dead, or wire it up if not (deletion is irreversible)",
        ))


# ---------- public ----------

# Importing every module is the expensive part of the scan, and on this tree
# it dominates everything else: the pass pulls in ui.py and main.py, which load
# PyQt6 and QtWebEngine. Measured over 138 files:
#
#   detect(do_import=False)  ~3s    syntax + size + hotspots + todos + orphans
#   detect(do_import=True)   ~76s   the above, plus a real import of every module
#
# 76s is acceptable for a check the user asks for by name. It is not acceptable
# for the mind's daily background scan, where it would stall a tick. It is also
# the only step that EXECUTES the code it inspects, so the safe default is off.
#
# Pass do_import=True when a deeper check is worth ~76s, e.g. an explicit
# selfcheck_scan the user asked for. Leave it off for anything automatic.
def detect(project_root: Path | None = None, do_import: bool = False) -> Report:
    """Scan the codebase and return a Report. Read-only, never raises."""
    global ROOT
    if project_root is not None:
        ROOT = project_root.resolve()

    files = _walk(ROOT)
    rep = Report(files_scanned=len(files))

    for f in files:
        # Every per-file step is independently guarded. The docstring above
        # promises this function never raises, and a live project actively
        # breaks that promise: files are edited, deleted and replaced while a
        # scan is running. One unreadable file must cost one finding, not the
        # whole report -- and not the caller's tick, which is what a leaked
        # FileNotFoundError used to do (it surfaced out of the autonomous
        # mind's _maybe_self_scan and killed the tick).
        try:
            rep.total_lines += f.read_text(encoding="utf-8").count("\n") + 1
        except Exception:
            pass
        try:
            tree = _check_syntax(f, rep)
            if tree is not None:
                _check_size(f, tree, rep)
            if do_import:
                _check_import(f, rep)
            _check_todos(f, rep)
        except Exception as e:
            rep.findings.append(Finding(
                kind="syntax", severity="low", path=_rel(f),
                message=f"skipped during scan: {type(e).__name__}: {e}",
                fix_hint="re-run the scan if this file exists and looks fine",
            ))

    _check_orphans(files, rep)
    return rep


def detect_to_json(project_root: Path | None = None, do_import: bool = False) -> str:
    rep = detect(project_root, do_import=do_import)
    return json.dumps(
        {"files": rep.files_scanned, "lines": rep.total_lines,
         "findings": [f.as_dict() for f in rep.findings]},
        indent=2,
    )
