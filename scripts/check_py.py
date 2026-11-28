# scripts/check_py.py
# Python file health checker for JARVIS.
# Reports: syntax, imports, size, orphans, missing docstrings, TODO/FIXME,
# and the specific docstring-quote bug this project has hit repeatedly.
#
# Usage:
#   python scripts/check_py.py                  # full report
#   python scripts/check_py.py --json           # machine-readable
#   python scripts/check_py.py --strict         # non-zero exit on any issue
#   python scripts/check_py.py --no-import      # skip import test (fast)
#   python scripts/check_py.py path/to/file.py  # single file
#   python scripts/check_py.py core/mind        # a directory

import argparse
import ast
import importlib
import io
import json
import sys
import traceback
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import dataclass, field, asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

SKIP_DIRS = {
    "venv", ".venv", "env", ".env",
    "__pycache__", ".git", "node_modules",
    "build", "dist", ".pytest_cache", ".mypy_cache",
    ".ruff_cache", "site-packages",
    "models",
    "data",
    "logs",
    "static",
}

# Files > this many lines are flagged as "too large - consider splitting"
LARGE_FILE_LINES = 800
# Files > this many lines are flagged as "critical - must split"
HUGE_FILE_LINES = 2000
# Functions/classes over these are flagged as hotspots
LONG_FUNCTION_LINES = 300
LONG_CLASS_LINES = 500

# Entry points and dynamically-loaded files that must never count as orphans.
NEVER_ORPHAN_STEMS = {"__init__", "__main__", "main", "setup", "conftest"}


@dataclass
class FileReport:
    path: str
    lines: int = 0
    bytes: int = 0
    syntax_ok: bool = True
    syntax_error: str = ""
    import_ok: bool = True
    import_error: str = ""
    imported: bool = False
    has_module_docstring: bool = False
    todos: list = field(default_factory=list)
    functions: int = 0
    classes: int = 0
    longest_function: tuple = ("", 0)
    classes_over_500: list = field(default_factory=list)
    issues: list = field(default_factory=list)


def walk_py(root: Path, target: Path | None) -> list[Path]:
    if target is not None:
        if target.is_dir():
            files = [p for p in target.rglob("*.py")
                     if not any(part in SKIP_DIRS for part in p.parts)]
            return sorted(files)
        return [target]
    files = []
    for p in root.rglob("*.py"):
        if any(part in SKIP_DIRS for part in p.parts):
            continue
        files.append(p)
    return sorted(files)


def module_name(path: Path, root: Path) -> str | None:
    try:
        rel = path.relative_to(root)
    except ValueError:
        return None
    if rel.name == "__init__.py":
        return ".".join(rel.parent.parts) or None
    return ".".join(rel.with_suffix("").parts)


def check_syntax(path: Path) -> tuple[bool, str, ast.AST | None]:
    try:
        src = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return False, "not valid UTF-8", None
    try:
        tree = ast.parse(src)
        return True, "", tree
    except SyntaxError as e:
        msg = e.msg or ""
        line = e.lineno or 0
        if line <= 2 and "unterminated" in msg.lower():
            return False, (f"line {line}: likely a header written as \" instead of "
                           f"\" - {msg}"), None
        return False, f"line {line}: {msg}", None


def check_import(path: Path, root: Path) -> tuple[bool, str]:
    mod = module_name(path, root)
    if mod is None:
        return True, "(outside project root)"
    sys.path.insert(0, str(root))
    added = True
    try:
        if mod in sys.modules:
            importlib.reload(sys.modules[mod])
        else:
            buf_out, buf_err = io.StringIO(), io.StringIO()
            with redirect_stdout(buf_out), redirect_stderr(buf_err):
                importlib.import_module(mod)
        return True, ""
    except SyntaxError as e:
        return False, f"SyntaxError at import: {e.msg} (line {e.lineno})"
    except ImportError as e:
        return False, f"ImportError: {e}"
    except SystemExit:
        return True, "(module exits on import - treated as OK)"
    except Exception as e:
        tb = traceback.format_exc(limit=4)
        return False, f"{type(e).__name__}: {e}\n{tb}"
    finally:
        if added and str(root) in sys.path:
            sys.path.remove(str(root))


def analyse_ast(tree: ast.AST) -> dict:
    out = {
        "has_module_docstring": False,
        "functions": 0,
        "classes": 0,
        "longest_function": ("", 0),
        "classes_over_500": [],
    }
    if (tree.body and isinstance(tree.body[0], ast.Expr)
            and isinstance(tree.body[0].value, ast.Constant)
            and isinstance(tree.body[0].value.value, str)):
        out["has_module_docstring"] = True

    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out["functions"] += 1
            if node.body:
                length = (node.body[-1].lineno or node.lineno) - node.lineno
                if length > out["longest_function"][1]:
                    out["longest_function"] = (node.name, length)
        elif isinstance(node, ast.ClassDef):
            out["classes"] += 1
            if node.body:
                length = (node.body[-1].lineno or node.lineno) - node.lineno
                if length > LONG_CLASS_LINES:
                    out["classes_over_500"].append((node.name, length))
    return out


def scan_todos(src: str) -> list:
    markers = ("TODO", "FIXME", "HACK", "XXX", "BUG")
    out = []
    for i, line in enumerate(src.splitlines(), 1):
        for m in markers:
            if m in line:
                out.append(f"line {i}: {line.strip()[:100]}")
                break
    return out


def analyse_file(path: Path, root: Path, do_import: bool = True) -> FileReport:
    try:
        rel = str(path.relative_to(root))
    except ValueError:
        rel = str(path)
    rep = FileReport(path=rel)

    try:
        src = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        rep.syntax_ok = False
        rep.syntax_error = "not valid UTF-8"
        rep.issues.append("cannot read file as UTF-8")
        return rep

    rep.bytes = len(src.encode("utf-8"))
    rep.lines = src.count("\n") + 1

    if rep.lines > HUGE_FILE_LINES:
        rep.issues.append(
            f"CRITICAL: {rep.lines} lines - must split (> {HUGE_FILE_LINES})")
    elif rep.lines > LARGE_FILE_LINES:
        rep.issues.append(
            f"large file: {rep.lines} lines - consider splitting (> {LARGE_FILE_LINES})")

    ok, err, tree = check_syntax(path)
    rep.syntax_ok = ok
    rep.syntax_error = err
    if not ok:
        rep.issues.append(f"syntax error: {err}")
        return rep

    if tree:
        info = analyse_ast(tree)
        rep.has_module_docstring = info["has_module_docstring"]
        rep.functions = info["functions"]
        rep.classes = info["classes"]
        rep.longest_function = info["longest_function"]
        rep.classes_over_500 = info["classes_over_500"]

        if not rep.has_module_docstring:
            rep.issues.append("no module docstring")
        if rep.longest_function[1] > LONG_FUNCTION_LINES:
            rep.issues.append(
                f"function '{rep.longest_function[0]}' is "
                f"{rep.longest_function[1]} lines - should be split")
        for cls, length in rep.classes_over_500:
            rep.issues.append(f"class '{cls}' is {length} lines - should be split")

    rep.todos = scan_todos(src)
    if rep.todos:
        rep.issues.append(f"{len(rep.todos)} TODO/FIXME marker(s)")

    if do_import and path.name != "__init__.py":
        imp_ok, imp_err = check_import(path, root)
        rep.import_ok = imp_ok
        rep.import_error = imp_err
        if not imp_ok:
            rep.issues.append(f"import failed: {imp_err.splitlines()[0]}")

    return rep


def collect_imports(reports: list, root: Path) -> set:
    """Every module path referenced by an import anywhere in the project."""
    imported: set = set()
    for rep in reports:
        path = root / rep.path
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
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
                # e.g. "core.mind.self_explain" or "plugins.rss_digest": this
                # project resolves tools by name at runtime, so a module named
                # only in a string is still live and must not read as an orphan.
                val = node.value.strip()
                if val and all(c.isalnum() or c in "._" for c in val):
                    imported.add(val)
                    imported.add(val.split(".")[-1])
    return imported


def mark_orphans(reports: list, root: Path) -> list:
    imported = collect_imports(reports, root)
    orphans = []
    for rep in reports:
        stem = Path(rep.path).stem
        mod = rep.path.replace("/", ".").replace("\\", ".").removesuffix(".py")
        if stem in NEVER_ORPHAN_STEMS:
            rep.imported = True
            continue
        # plugins/*.py (except _-prefixed ones) are loaded by convention by
        # core/plugin_loader.py via spec_from_file_location, so a plain "not
        # imported anywhere" test would flag every single plugin. Treat them as
        # live unless their own load failed.
        if (rep.path.startswith("plugins")
                and not stem.startswith("_")
                and rep.import_ok):
            rep.imported = True
            continue
        if stem in imported or mod in imported:
            rep.imported = True
        else:
            orphans.append(rep.path)
    return orphans


def print_report(reports: list, orphans: list, root: Path) -> None:
    total_lines = sum(r.lines for r in reports)
    syntax_fail = [r for r in reports if not r.syntax_ok]
    import_fail = [r for r in reports if r.syntax_ok and not r.import_ok]
    large = [r for r in reports if r.lines > LARGE_FILE_LINES]
    no_doc = [r for r in reports if r.syntax_ok and not r.has_module_docstring]
    todos_total = sum(len(r.todos) for r in reports)

    print("=" * 70)
    print(f"JARVIS Python file check - {root}")
    print("=" * 70)
    print(f"Files scanned:      {len(reports)}")
    print(f"Total lines:        {total_lines:,}")
    print(f"Syntax errors:      {len(syntax_fail)}")
    print(f"Import errors:      {len(import_fail)}")
    print(f"Files > {LARGE_FILE_LINES} lines:   {len(large)}")
    print(f"Missing docstring:  {len(no_doc)}")
    print(f"Possible orphans:   {len(orphans)}")
    print(f"TODO/FIXME markers: {todos_total}")
    print()

    if syntax_fail:
        print("--- SYNTAX ERRORS ---")
        for r in syntax_fail:
            print(f"  {r.path}")
            print(f"    {r.syntax_error}")
        print()

    if import_fail:
        print("--- IMPORT ERRORS ---")
        for r in import_fail:
            print(f"  {r.path}")
            for line in r.import_error.splitlines()[:3]:
                print(f"    {line}")
        print()

    if large:
        print(f"--- LARGE FILES (> {LARGE_FILE_LINES} lines) ---")
        for r in sorted(large, key=lambda x: -x.lines):
            marker = "!!!" if r.lines > HUGE_FILE_LINES else "   "
            print(f"  {marker} {r.lines:>5} lines  {r.path}")
        print()

    hot = [r for r in reports if r.longest_function[1] > 200 or r.classes_over_500]
    if hot:
        print("--- HOTSPOTS (long functions / classes) ---")
        for r in hot:
            if r.longest_function[1] > 200:
                print(f"  {r.path}")
                print(f"    function {r.longest_function[0]}: "
                      f"{r.longest_function[1]} lines")
            for cls, length in r.classes_over_500:
                print(f"    class {cls}: {length} lines")
        print()

    if orphans:
        print("--- POSSIBLE ORPHANS (never imported by name) ---")
        for o in orphans:
            print(f"  {o}")
        print("  (heuristic - dynamic imports cause false positives)")
        print()

    print("--- PER-FILE DETAIL (files with issues) ---")
    shown = 0
    for r in sorted(reports, key=lambda x: x.path):
        if not r.issues:
            continue
        shown += 1
        print(f"  {r.path}")
        for iss in r.issues:
            print(f"    - {iss}")
    if shown == 0:
        print("  (none)")
    print()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("target", nargs="?", help="file or directory to check")
    ap.add_argument("--json", action="store_true", help="emit JSON")
    ap.add_argument("--strict", action="store_true",
                    help="exit non-zero if any issue is found")
    ap.add_argument("--no-import", dest="do_import", action="store_false",
                    help="skip the import test (much faster)")
    args = ap.parse_args()

    target = Path(args.target).resolve() if args.target else None
    files = walk_py(ROOT, target)
    if not files:
        print("No .py files found.", file=sys.stderr)
        return 1

    reports = [analyse_file(f, ROOT, do_import=args.do_import) for f in files]
    orphans = mark_orphans(reports, ROOT)

    if args.json:
        print(json.dumps(
            {"reports": [asdict(r) for r in reports],
             "orphans": orphans,
             "root": str(ROOT)},
            indent=2))
    else:
        print_report(reports, orphans, ROOT)

    # A syntax error is always a hard failure, even without --strict: a file that
    # cannot be parsed is broken, and a checker that reports it but exits 0 is
    # useless in CI. --strict widens this to every kind of issue.
    hard_fail = any((not r.syntax_ok) or (not r.import_ok) for r in reports)
    if hard_fail:
        return 1
    if args.strict:
        any_issue = any(r.issues for r in reports)
        return 1 if any_issue else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
