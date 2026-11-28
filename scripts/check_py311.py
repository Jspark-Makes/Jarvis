"""
scripts/check_py311.py — prove the source still parses as Python 3.11.

WHY THIS EXISTS
    This machine runs Python 3.12, and a 3.12 interpreter will happily compile
    syntax that 3.11 rejects (PEP 701 f-string re-use of quotes, for example).
    The project promises 3.11 compatibility, so "it runs here" is not proof.

    `ast.parse` has a `feature_version` argument that compiles against an older
    GRAMMAR. Passing (3, 11) makes any post-3.11 syntax a SyntaxError here,
    without needing a second interpreter installed.

WHAT IT DOES NOT CHECK
    Grammar only. A 3.12-only *library* (e.g. `itertools.batched`) still imports
    lazily at runtime and would pass this check. That is a dependency question,
    answered by requirements.txt pins, not by the parser.

USAGE
    python scripts/check_py311.py            # exit 1 on any violation
    python scripts/check_py311.py --quiet
"""
from __future__ import annotations

import argparse
import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {
    ".git", "__pycache__", ".pytest_cache", ".vscode", "output", "logs",
    "data", "web_ui", "flight_tracker", "node_modules", ".venv", "venv",
}
TARGET = (3, 11)


def iter_sources() -> list[Path]:
    files: list[Path] = []
    for path in ROOT.rglob("*.py"):
        rel = path.relative_to(ROOT)
        if any(part in SKIP_DIRS for part in rel.parts):
            continue
        # Templates are not modules: they are `%`-formatted strings that only
        # become Python after substitution, so they legitimately do not parse.
        if "templates" in rel.parts:
            continue
        files.append(path)
    return sorted(files)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()

    files = iter_sources()
    failures: list[tuple[Path, SyntaxError]] = []
    for path in files:
        try:
            source = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            print(f"  UNREADABLE  {path.relative_to(ROOT)}: {exc}")
            continue
        try:
            ast.parse(source, filename=str(path), feature_version=TARGET)
        except SyntaxError as exc:
            failures.append((path, exc))

    if failures:
        print(f"Python {TARGET[0]}.{TARGET[1]} grammar check FAILED for "
              f"{len(failures)} of {len(files)} files:")
        for path, exc in failures:
            print(f"  {path.relative_to(ROOT)}:{exc.lineno}: {exc.msg}")
        return 1

    if not args.quiet:
        print(f"Python {TARGET[0]}.{TARGET[1]} grammar check passed for {len(files)} files.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
