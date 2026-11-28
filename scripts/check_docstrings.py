# Catches the recurring file-creation bug that has bitten this project several
# times: a module whose header was written as `"` instead of `"""`, producing a
# SyntaxError on line 1 or 2 that is easy to misread as something else.
#
#   python scripts/check_docstrings.py [files...]
#
# With no arguments it walks the project. Exits non-zero on any finding, so it
# works as a pre-commit hook.

import ast
import sys
from pathlib import Path

SKIP_DIRS = {".git", "__pycache__", ".venv", "venv", "node_modules", "build", "dist"}


def check(path: Path) -> str | None:
    try:
        source = path.read_text(encoding="utf-8")
    except Exception as exc:
        return f"{path}: could not read ({exc})"
    try:
        ast.parse(source)
        return None
    except SyntaxError as exc:
        message = (exc.msg or "").lower()
        line = exc.lineno or 0
        if line <= 2 and "unterminated" in message:
            return (f"{path}:{line}: likely a header written as \" instead of \"\" "
                    f"- use a # comment header to avoid this")
        return f"{path}:{line}: {exc.msg}"


def iter_python_files(root: Path):
    for candidate in root.rglob("*.py"):
        if any(part in SKIP_DIRS for part in candidate.parts):
            continue
        yield candidate


def main(argv: list[str]) -> int:
    targets = []
    if argv:
        for name in argv:
            path = Path(name)
            if path.is_dir():
                targets.extend(iter_python_files(path))
            elif path.suffix == ".py":
                targets.append(path)
    else:
        targets = list(iter_python_files(Path.cwd()))

    problems = [finding for finding in (check(p) for p in targets) if finding]
    if problems:
        print("Header problems found:")
        for line in problems:
            print("  " + line)
        return 1
    print(f"OK: {len(targets)} Python file(s) parse cleanly.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
