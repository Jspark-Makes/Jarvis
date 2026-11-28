#!/usr/bin/env python3
"""
Project organiser for JARVIS. READ-ONLY BY DEFAULT.

Scans this repository, writes organize_report.txt, and deletes nothing unless
you name a category AND pass --yes (or answer the interactive prompt).

    python tools/organize.py                      scan + write report
    python tools/organize.py --show               scan + write + print stdout
    python tools/organize.py --delete cache       print list, ask, delete on 'y'
    python tools/organize.py --delete cache --yes print list, delete

The report also lists duplicates, orphans, near-duplicates, protected selfcheck
snapshots and large source files. Those categories are REPORT-ONLY: the script
refuses to accept them as a --delete argument. Deleting a duplicate or an
"orphan" is a judgement call about code, not housekeeping, and this tool will
not make that call for you.

Design notes that matter:

  * PROTECTED paths are matched by path SEGMENT, not by extension. A backup
    file is protected if any part of its path is data/selfcheck, whichever
    suffix it happens to carry. This survives a future refactor that puts a
    .orig or a .tmp in the snapshot store.
  * "Orphaned" is a heuristic, and a deliberately conservative one. A .py file
    is only reported when NOTHING in the project imports it -- checked against
    normal imports, importlib.import_module(), from-imports, and bare string
    literals that look like module paths. Anything it cannot decide is left
    unreported rather than guessed at.
  * Exit codes: 0 = ok, 2 = bad usage. Bad usage is a hard stop, never a
    fallback ("--delete all" does not quietly mean everything).
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import os
import re
import shutil
import sys
import time
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

# ── configuration ───────────────────────────

ROOT = Path(__file__).resolve().parent.parent
REPORT_PATH = ROOT / "organize_report.txt"

# Top-level directories this tool owns nothing in. Two distinct reasons:
#
#   * BULK_DATA_DIRS are binary/large and not source at all -- walking them
#     makes every scan read gigabytes of wallpapers and journal JSONL to
#     report nothing actionable.
#   * GENERATED_DIRS are runtime state the app rewrites. Offering them for
#     deletion is not housekeeping, it is data loss.
#
# They must be added to EXCLUDED_DIR_NAMES as well as to EXCLUDED_DIR_NAMES_LOWER:
# is_protected() folds a relpath to lowercase before matching against
# PROTECTED_RELATIVE_PATHS, which are lowercase, so an uppercase entry would
# never match. Keeping both sets makes that requirement explicit.
BULK_DATA_DIRS = {"data", "logs", "output", "memory", "config", "skills"}
GENERATED_DIRS = {"models", "generated_docs", ".vscode", ".idea"}

# Directories never walked. Names, compared case-insensitively at any depth.
EXCLUDED_DIR_NAMES = {
    "models", "data", "logs", "output", "memory", "config", "skills",
    "generated_docs", "venv", ".venv", ".git",
    "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache",
    "node_modules", ".idea", ".vscode",
}
EXCLUDED_DIR_NAMES_LOWER = {n.lower() for n in EXCLUDED_DIR_NAMES}

# Path segments (case-insensitive) that no delete category may ever touch.
PROTECTED_SEGMENTS = {"selfcheck"}

# Files that are protected by exact relative path.
#
# config/api_keys.json is NOT here: config/ is an excluded directory (above) and
# is therefore never scanned at all, so the entry could only ever be dead
# configuration in this file. PROTECTED_RELATIVE_PATHS is for files inside
# directories that ARE walked.
PROTECTED_RELATIVE_PATHS = {
    "core/mind/safety.py",
    "core/mind/arbiter.py",
    "core/mind/policy.py",
    "core/confirm.py",
    "core/undo.py",
    "main.py",
    "ui.py",
}

BACKUP_SUFFIXES = (".bak", "*~", ".orig", ".tmp", ".old")

# Category -> one-line description, used in --help and error output.
DELETE_CATEGORIES = {
    "cache":   "cache artifacts (__pycache__, *.pyc, .pytest_cache, .mypy_cache, .ruff_cache)",
    "backups": "backup files (*.bak, *~, *.orig, *.tmp, *.old), excluding protected selfcheck stores",
    "empty":   "0-byte files and empty directories",
    "logs":    "log files older than 7 days",
}

CACHE_DIR_NAMES = {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"}
CACHE_FILE_SUFFIXES = (".pyc", ".pyo")
LOG_AGE_DAYS = 7
LARGE_SOURCE_BYTES = 2 * 1024 * 1024
SNAPSHOT_STALE_DAYS = 7


# ── filesystem helpers ──────────────────────

def iter_dirs(root: Path):
    """Yield every directory under root, skipping excluded ones entirely."""
    for dirpath, dirnames, _ in os.walk(root):
        dirnames[:] = [d for d in dirnames if d.lower() not in EXCLUDED_DIR_NAMES_LOWER]
        here = Path(dirpath)
        for name in dirnames:
            yield here / name


def iter_files(root: Path):
    """Yield (Path, relpath) for every file, skipping excluded directories."""
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d.lower() not in EXCLUDED_DIR_NAMES_LOWER]
        here = Path(dirpath)
        for name in filenames:
            p = here / name
            try:
                rel = p.relative_to(root).as_posix()
            except ValueError:
                continue
            yield p, rel


def is_protected(relpath: str) -> bool:
    """True if this relative path may never be deleted.

    Two rules, both deliberately broad:
      1. the exact protected file list;
      2. any path containing a protected SEGMENT anywhere -- so
         data/selfcheck/snapshots/foo.py.orig is protected even though it is a
         .orig, and /x/selfcheck/y.tmp is protected too.

    The reason is asymmetric: keeping a stale .bak costs a few kilobytes, while
    deleting the snapshot store destroys the only rollback for a self-repair.
    """
    # Substring match on each segment, NOT equality. A probe caught the exact
    # form failing: a directory named probe_selfcheck/ contains the string but
    # is not equal to it, so its .bak files were offered for deletion. Matching
    # on substring means selfcheck, selfcheck_v2 and 02_selfcheck all count.
    # Over-protecting is the correct direction -- a stale .bak costs kilobytes,
    # while deleting the snapshot store destroys the only rollback for a
    # self-repair.
    norm = relpath.replace("\\", "/").lower()
    if norm in PROTECTED_RELATIVE_PATHS:
        return True
    return any(seg in part
               for part in norm.split("/")
               for seg in PROTECTED_SEGMENTS)


def human_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024.0
    return f"{n:.1f} GB"


def sha256(path: Path, chunk: int = 1 << 20) -> str | None:
    try:
        h = hashlib.sha256()
        with path.open("rb") as fh:
            while True:
                block = fh.read(chunk)
                if not block:
                    break
                h.update(block)
        return h.hexdigest()
    except OSError:
        return None


# ── import graph: who imports what ──────────────────────────

# Matches a string literal that looks like a module path, e.g.
# "plugins.foo", "core.mind.safety", "actions.web_search".
_MODULE_LITERAL_RE = re.compile(r"^[A-Za-z_][\w]*(\.[A-Za-z_][\w]*)*$")


def _module_of(relpath: str) -> str:
    """actions/foo.py -> actions.foo ; actions/__init__.py -> actions."""
    p = relpath[:-3] if relpath.endswith(".py") else relpath
    p = p.replace("\\", "/")
    if p.endswith("/__init__"):
        p = p[: -len("/__init__")]
    return p.replace("/", ".")


def collect_imported_targets(root: Path) -> tuple[set[str], set[str]]:
    """Return (dotted module names referenced, bare module basenames referenced).

    Deliberately over-inclusive. A false "this file IS imported" leaves a real
    orphan on disk, which is the safe direction to be wrong in. A false "this
    file is ORPHANED" invites the user to delete live code.
    """
    dotted: set[str] = set()
    basenames: set[str] = set()

    for path, rel in iter_files(root):
        if not rel.endswith(".py"):
            continue
        try:
            src = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        try:
            tree = ast.parse(src)
        except SyntaxError:
            # A file that will not parse is not a trustworthy source of import
            # facts. Fall back to a regex pass so its imports still count.
            tree = None

        if tree is not None:
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        dotted.add(alias.name)
                        basenames.add(alias.name.split(".")[0])
                elif isinstance(node, ast.ImportFrom):
                    if node.module:
                        dotted.add(node.module)
                        basenames.add(node.module.split(".")[0])
                        for alias in node.names:
                            dotted.add(f"{node.module}.{alias.name}")
                    else:
                        # `from . import foo` / relative imports.
                        for alias in node.names:
                            dotted.add(alias.name)
                            basenames.add(alias.name)
                elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                    val = node.value.strip()
                    if _MODULE_LITERAL_RE.match(val) and "." in val:
                        dotted.add(val)
                        basenames.add(val.split(".")[0])

        # Regex pass regardless of parse success. Catches string literals built
        # by concatenation and import_module("x.y") forms inside f-strings etc.
        for m in re.finditer(r"""["']([A-Za-z_][\w]*(?:\.[A-Za-z_][\w]*)+)["']""", src):
            val = m.group(1)
            dotted.add(val)
            basenames.add(val.split(".")[0])

    return dotted, basenames


def find_orphans(root: Path, all_py: list[tuple[Path, str]]) -> list[tuple[Path, str]]:
    """Python files that nothing in the project imports.

    Exclusions, each because the file is reachable without an import statement:
      * plugins/**          - loaded dynamically by plugin_loader from the
                              filename; never mentioned by name anywhere.
      * tools/**            - developer scripts, run from the shell.
      * setup.py, conftest.py - invoked by tooling.
      * __init__.py         - package marker, imported by virtue of being there.
      * __main__.py         - entry point, run as a module.
      * anything under tests/ - collected by the test runner.
    """
    dotted, basenames = collect_imported_targets(root)

    orphans: list[tuple[Path, str]] = []
    for path, rel in all_py:
        norm = rel.replace("\\", "/")
        top = norm.split("/", 1)[0]
        name = Path(norm).name

        if top in {"plugins", "tools", "tests"}:
            continue
        if name in {"__init__.py", "__main__.py", "conftest.py", "setup.py"}:
            continue

        module = _module_of(norm)
        # Imported by dotted name, by any parent package, or by bare basename.
        if module in dotted:
            continue
        if any(module.startswith(d + ".") for d in dotted):
            continue
        if name[:-3] in basenames:
            continue
        # A parent package being imported does not import this module, but if
        # the module name appears as a dotted suffix anywhere, treat it as used.
        if any(d.endswith("." + module) for d in dotted):
            continue

        orphans.append((path, norm))

    return sorted(orphans, key=lambda t: t[1])


# ── near-duplicate detection ────────────────────────────────

def top_level_names(path: Path) -> set[str]:
    """Function and class names defined at module level."""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, SyntaxError):
        return set()
    names = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
    return names


def find_near_duplicates(all_py: list[tuple[Path, str]]) -> list[tuple[str, str, list[str]]]:
    """Pairs of .py files whose top-level function/class name sets overlap heavily.

    Jaccard similarity on the name sets. Reports pairs at >= 0.6 with at least
    3 shared names, which catches a copy that was lightly edited without
    flagging two files that merely both define `run` and `main`.
    """
    sigs: dict[str, set[str]] = {}
    for path, rel in all_py:
        names = top_level_names(path)
        if len(names) >= 3:
            sigs[rel] = names

    rels = sorted(sigs)
    pairs = []
    for i in range(len(rels)):
        for j in range(i + 1, len(rels)):
            a, b = rels[i], rels[j]
            sa, sb = sigs[a], sigs[b]
            shared = sa & sb
            if len(shared) < 3:
                continue
            union = sa | sb
            jaccard = len(shared) / len(union) if union else 0.0
            if jaccard >= 0.6:
                pairs.append((a, b, sorted(shared)))
    return pairs


# ── individual scans ────────────────────────

def scan_duplicates(all_files: list[tuple[Path, str]]) -> dict[str, list[str]]:
    """SHA-256 identical files. Returns digest -> [relpaths]."""
    by_hash: dict[str, list[str]] = defaultdict(list)
    by_size: dict[int, list[tuple[Path, str]]] = defaultdict(list)
    for path, rel in all_files:
        try:
            by_size[path.stat().st_size].append((path, rel))
        except OSError:
            continue
    for size, entries in by_size.items():
        if size == 0 or len(entries) < 2:
            continue
        for path, rel in entries:
            digest = sha256(path)
            if digest:
                by_hash[digest].append(rel)
    return {h: sorted(rs) for h, rs in by_hash.items() if len(rs) > 1}


def scan_cache(root: Path, all_dirs: list[Path], all_files: list[tuple[Path, str]]):
    """Cache dirs and stray compiled artifacts. Returns (deletable, protected)."""
    deletable, protected = [], []
    for d in all_dirs:
        if d.name.lower() in CACHE_DIR_NAMES:
            rel = d.relative_to(root).as_posix()
            (protected if is_protected(rel) else deletable).append(rel + "/")
    for path, rel in all_files:
        name = path.name
        if name.endswith(CACHE_FILE_SUFFIXES) or name.endswith(".pyc"):
            (protected if is_protected(rel) else deletable).append(rel)
    return sorted(deletable), sorted(protected)


def scan_backups(root: Path, all_files: list[tuple[Path, str]]):
    """Backup-suffixed files. Returns (deletable, protected, selfcheck_store)."""
    deletable, protected = [], []
    selfcheck: list[tuple[str, float]] = []
    for path, rel in all_files:
        name = path.name
        hit = name.endswith("*~") or any(name.endswith(s) for s in BACKUP_SUFFIXES)
        # `.bak.meta` sidecars belong to the snapshot store; include them so the
        # protected heading shows a complete, restorable picture.
        if name.endswith(".bak.meta"):
            hit = True
        if not hit:
            continue
        if is_protected(rel):
            try:
                mtime = path.stat().st_mtime
            except OSError:
                mtime = 0.0
            if rel.startswith("data/selfcheck") or "/selfcheck/" in rel:
                selfcheck.append((rel, mtime))
            protected.append(rel)
        else:
            deletable.append(rel)
    selfcheck.sort(key=lambda t: t[1], reverse=True)
    return sorted(deletable), sorted(protected), selfcheck


def scan_empty(root: Path, all_dirs: list[Path], all_files: list[tuple[Path, str]]):
    """0-byte files and directories with no entries. Returns (files, dirs, protected)."""
    # A 0-byte __init__.py is routed to the protected bucket, never to the
    # deletable list. It is empty by convention (it is a package marker) and
    # removing it breaks the import of every module in that package. An
    # 'empty file' report that recommends deleting one is worse than none.
    empty_files, protected = [], []
    for path, rel in all_files:
        try:
            if path.stat().st_size != 0:
                continue
        except OSError:
            continue
        if path.name == "__init__.py":
            protected.append(rel + "   (package marker - kept)")
        elif is_protected(rel):
            protected.append(rel)
        else:
            empty_files.append(rel)
    empty_dirs = []
    for d in all_dirs:
        rel = d.relative_to(root).as_posix()
        try:
            if any(d.iterdir()):
                continue
        except OSError:
            continue
        if is_protected(rel):
            protected.append(rel + "/")
        else:
            empty_dirs.append(rel + "/")
    return sorted(empty_files), sorted(empty_dirs), sorted(protected)


def scan_logs(root: Path, all_files: list[tuple[Path, str]]):
    """Log files older than LOG_AGE_DAYS. Returns (deletable, protected)."""
    cutoff = time.time() - LOG_AGE_DAYS * 86400
    deletable, protected = [], []
    for path, rel in all_files:
        if not (rel.endswith(".log") or ".log." in rel or rel.endswith(".log1")):
            continue
        try:
            if path.stat().st_mtime >= cutoff:
                continue
        except OSError:
            continue
        (protected if is_protected(rel) else deletable).append(rel)
    return sorted(deletable), sorted(protected)


def scan_large(root: Path, all_files: list[tuple[Path, str]]):
    """Source files over LARGE_SOURCE_BYTES. Any extension, report-only."""
    big = []
    for path, rel in all_files:
        try:
            size = path.stat().st_size
        except OSError:
            continue
        if size > LARGE_SOURCE_BYTES:
            big.append((rel, size))
    return sorted(big, key=lambda t: -t[1])


def scan_stale_snapshots(root: Path, selfcheck: list[tuple[str, float]]):
    """Selfcheck snapshots older than SNAPSHOT_STALE_DAYS. Report-only."""
    cutoff = time.time() - SNAPSHOT_STALE_DAYS * 86400
    return [(rel, mtime) for rel, mtime in selfcheck if mtime and mtime < cutoff]


# ── report ──────────────────

def build_report(root: Path) -> dict:
    all_dirs = sorted(iter_dirs(root))
    all_files = sorted(iter_files(root), key=lambda t: t[1])
    all_py = [(p, r) for p, r in all_files if r.endswith(".py")]

    duplicates = scan_duplicates(all_files)
    orphans = find_orphans(root, all_py)
    near_dupes = find_near_duplicates(all_py)
    cache, cache_protected = scan_cache(root, all_dirs, all_files)
    backups, backups_protected, selfcheck = scan_backups(root, all_files)
    empty_files, empty_dirs, empty_protected = scan_empty(root, all_dirs, all_files)
    logs, logs_protected = scan_logs(root, all_files)
    large = scan_large(root, all_files)
    stale_snaps = scan_stale_snapshots(root, selfcheck)

    return {
        "root": root,
        "counts": {"dirs": len(all_dirs), "files": len(all_files), "python": len(all_py)},
        "duplicates": duplicates,
        "orphans": orphans,
        "near_dupes": near_dupes,
        "cache": cache,
        "backups": backups,
        "empty_files": empty_files,
        "empty_dirs": empty_dirs,
        "logs": logs,
        "large": large,
        "selfcheck": selfcheck,
        "stale_snaps": stale_snaps,
        "protected_elsewhere": sorted(set(cache_protected + backups_protected
                                          + empty_protected + logs_protected)),
    }


def render_report(data: dict) -> str:
    L: list[str] = []
    a = L.append
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    a("=" * 78)
    a("JARVIS PROJECT ORGANISATION REPORT")
    a(f"Generated: {now}")
    a(f"Root:      {data['root']}")
    a("Mode:      READ-ONLY (no file was modified by this scan)")
    a("=" * 78)
    a("")

    c = data["counts"]
    a(f"Scanned {c['dirs']} directories, {c['files']} files ({c['python']} .py).")
    a("Excluded from the walk: models/, data/, logs/, output/, venv/, .venv/,")
    a("and everything under .git.")
    a("")

    # ---- exact duplicates ----
    a("-" * 78)
    a("1. EXACT DUPLICATES (identical SHA-256)  — REPORT ONLY, manual decision")
    a("-" * 78)
    if not data["duplicates"]:
        a("None found.")
    else:
        a("These are byte-for-byte identical. YOU choose which survives; this")
        a("tool will not. If both are live code, one is dead weight — but which")
        a("one is a question about your project, not about hashes.")
        a("")
        for i, (digest, rels) in enumerate(sorted(data["duplicates"].items(),
                                                 key=lambda kv: kv[1]), 1):
            try:
                size = human_size((data["root"] / rels[0]).stat().st_size)
            except OSError:
                size = "?"
            a(f"  [{i}] {digest[:16]}…  {size}  ({len(rels)} copies)")
            for rel in rels:
                a(f"        {rel}")
            a("")
    a("")

    # ---- orphans ----
    a("-" * 78)
    a("2. ORPHANED .py FILES (nothing imports them)  — REPORT ONLY")
    a("-" * 78)
    a("Checked against: import/from-import statements, importlib.import_module()")
    a("string literals, and any dotted string that could name a module. plugins/")
    a("and tools/ are excluded — plugins are loaded dynamically by filename and")
    a("tools/ are run from the shell.")
    a("")
    if not data["orphans"]:
        a("None found.")
    else:
        a("A file here is not necessarily dead. It may be a CLI you run directly,")
        a("an entry point, or referenced from a config or a shell script. Read it")
        a("before removing it.")
        a("")
        for path, rel in data["orphans"]:
            try:
                lines = sum(1 for _ in path.open("r", encoding="utf-8", errors="replace"))
            except OSError:
                lines = -1
            a(f"  {rel}    ({lines} lines)")
    a("")

    # ---- near duplicates ----
    a("-" * 78)
    a("3. NEAR-DUPLICATE .py FILES (overlapping definitions)  — REPORT ONLY")
    a("-" * 78)
    if not data["near_dupes"]:
        a("None found.")
    else:
        a("Similarity is Jaccard overlap of top-level function/class names")
        a("(threshold 0.6, at least 3 shared names). This finds files that share")
        a("structure — a copy that was lightly edited, or two modules that both")
        a("legitimately implement the same interface. Read before acting.")
        a("")
        for a_, b_, shared in data["near_dupes"]:
            a(f"  {a_}")
            a(f"  {b_}")
            a(f"      shared: {', '.join(shared[:12])}")
            a("")
    a("")

    # ---- cache ----
    a("-" * 78)
    a("4. CACHE ARTIFACTS  — DELETABLE (category: cache)")
    a("-" * 78)
    if not data["cache"]:
        a("None found.")
    else:
        total = 0
        for rel in data["cache"]:
            p = data["root"] / rel.rstrip("/")
            if p.is_dir():
                total += sum(f.stat().st_size for f in p.rglob("*")
                             if f.is_file() and not f.is_symlink())
            elif p.exists():
                total += p.stat().st_size
        a(f"{len(data['cache'])} items, about {human_size(total)}.")
        for rel in data["cache"]:
            a(f"  {rel}")
    a("")

    # ---- backups ----
    a("-" * 78)
    a("5. BACKUP FILES  — DELETABLE (category: backups)")
    a("-" * 78)
    if not data["backups"]:
        a("None found.")
    else:
        a(f"{len(data['backups'])} items.")
        for rel in data["backups"]:
            a(f"  {rel}")
    a("")

    # ---- empty ----
    a("-" * 78)
    a("6. EMPTY FILES AND DIRECTORIES  — DELETABLE (category: empty)")
    a("-" * 78)
    if not data["empty_files"] and not data["empty_dirs"]:
        a("None found.")
    else:
        if data["empty_files"]:
            a(f"0-byte files ({len(data['empty_files'])}):")
            for rel in data["empty_files"]:
                a(f"  {rel}")
            a("")
            a("A 0-byte .py file may be a placeholder you intend to fill. The")
            a("delete step will list it; check the list before answering y.")
            a("0-byte __init__.py files are NOT listed here — they are package")
            a("markers and removing one breaks that package's imports.")
            a("")
        if data["empty_dirs"]:
            a(f"Empty directories ({len(data['empty_dirs'])}):")
            for rel in data["empty_dirs"]:
                a(f"  {rel}")
            a("")
            a("An empty config/ directory is often created on demand by the app")
            a("at runtime (e.g. config/webengine_cache/). Removing it is safe but")
            a("pointless — it will be recreated on the next launch.")
    a("")

    # ---- logs ----
    a("-" * 78)
    a(f"7. LOGS OLDER THAN {LOG_AGE_DAYS} DAYS  — DELETABLE (category: logs)")
    a("-" * 78)
    if not data["logs"]:
        a("None found.")
    else:
        a(f"{len(data['logs'])} items. All strictly older than {LOG_AGE_DAYS} days.")
        for rel in data["logs"]:
            a(f"  {rel}")
    a("")

    # ---- large ----
    a("-" * 78)
    a("8. SOURCE FILES OVER 2 MB  — REPORT ONLY")
    a("-" * 78)
    if not data["large"]:
        a("None found.")
    else:
        for rel, size in data["large"]:
            a(f"  {human_size(size):>10}  {rel}")
        a("")
        a("Nothing to do automatically. A large source file is a hint to split it,")
        a("not a reason to delete it.")
    a("")

    # ---- selfcheck ----
    a("-" * 78)
    a("9. SELFCHECK SNAPSHOTS (protected — not deletable by this tool)")
    a("-" * 78)
    a("These are the rollback history for JARVIS's self-repair loop. Each .bak")
    a("is paired with a .bak.meta sidecar that records which source file it")
    a("restores; without the sidecar rollback.py refuses to act. NO delete")
    a("category in this tool can reach them — protection is by path segment")
    a("(data/selfcheck), not by extension.")
    a("")
    if not data["selfcheck"]:
        a("None present. data/selfcheck/snapshots/ is created on the first")
        a("self-repair, so an empty list here is normal on a healthy checkout.")
    else:
        a(f"{len(data['selfcheck'])} items:", "")
        for rel, mtime in data["selfcheck"]:
            stamp = datetime.fromtimestamp(mtime).strftime("%Y-%m-%d") if mtime else "unknown"
            a(f"  {stamp}  {rel}")
        a("")
        if data["stale_snaps"]:
            a(f"Of these, {len(data['stale_snaps'])} are older than")
            a(f"{SNAPSHOT_STALE_DAYS} days. If you have verified the current state is")
            a("good and no longer want that rollback history, remove them BY HAND:")
            a("    python -m core.selfcheck.rollback    (lists what can be restored)")
            a("This tool will not do it for you, by design.")
    a("")

    # ---- protected elsewhere ----
    if data["protected_elsewhere"]:
        a("-" * 78)
        a("10. OTHER PROTECTED PATHS MATCHED BY A DELETE CATEGORY (skipped)")
        a("-" * 78)
        a("These match a deletable category's pattern but sit under a protected")
        a("path. They are listed so you can see them, and excluded from deletion.")
        a("")
        for rel in data["protected_elsewhere"]:
            a(f"  {rel}")
        a("")

    a("=" * 78)
    a("END OF REPORT")
    a("=" * 78)
    return "\n".join(L) + "\n"


# ── deletion ────────────────────────────────

def items_for_category(data: dict, category: str) -> list[str]:
    if category == "cache":
        return list(data["cache"])
    if category == "backups":
        return list(data["backups"])
    if category == "empty":
        return list(data["empty_files"]) + list(data["empty_dirs"])
    if category == "logs":
        return list(data["logs"])
    return []


def delete_items(root: Path, rels: list[str]) -> tuple[int, int, list[str]]:
    """Delete the given relative paths. Returns (removed, bytes, errors).

    Every path is re-checked against is_protected() here, at the moment of
    deletion. The scan already filtered them, but re-checking means a bug in the
    scan cannot become a deleted snapshot.
    """
    removed = 0
    freed = 0
    errors: list[str] = []

    targets = [r.rstrip("/") for r in rels]
    # Deepest first, so a directory is removed after the files inside it.
    targets.sort(key=lambda r: (-r.count("/"), r))

    for rel in targets:
        if is_protected(rel):
            errors.append(f"REFUSED (protected): {rel}")
            continue
        target = (root / rel).resolve()
        # Containment check: never step outside the project root.
        try:
            target.relative_to(root.resolve())
        except ValueError:
            errors.append(f"REFUSED (outside root): {rel}")
            continue
        if not target.exists() and not target.is_symlink():
            continue
        try:
            if target.is_dir() and not target.is_symlink():
                size = sum(f.stat().st_size for f in target.rglob("*")
                           if f.is_file() and not f.is_symlink())
                shutil.rmtree(target)
                freed += size
            else:
                if target.is_symlink():
                    freed += 0
                else:
                    freed += target.stat().st_size
                target.unlink()
            removed += 1
        except OSError as e:
            errors.append(f"FAILED {rel}: {e}")

    return removed, freed, errors


# ── CLI ─────────────────────

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="organize.py",
        description="Scan the JARVIS project and report on clutter. Read-only by default.",
        epilog=(
            "Allowed --delete categories: "
            + ", ".join(sorted(DELETE_CATEGORIES))
            + ".  Duplicates, orphans and near-duplicates are report-only and "
              "are deliberately NOT accepted here."
        ),
    )
    parser.add_argument("--show", action="store_true",
                        help="also print the report to stdout")
    parser.add_argument("--delete", metavar="CATEGORY", default=None,
                        help="delete one safe category: " + ", ".join(sorted(DELETE_CATEGORIES)))
    parser.add_argument("--yes", action="store_true",
                        help="skip the confirmation prompt (requires --delete)")
    args = parser.parse_args(argv)

    # --yes on its own does nothing. A stray --yes in shell history must not
    # be able to delete anything, so this is a warning, not an error.
    if args.yes and not args.delete:
        print("Warning: --yes has no effect without --delete CATEGORY. Nothing was deleted.")
        print("         Allowed categories: " + ", ".join(sorted(DELETE_CATEGORIES)))
        args.yes = False

    # A bad category is a hard stop, with no "did you mean everything".
    if args.delete is not None and args.delete not in DELETE_CATEGORIES:
        print(f"Error: '{args.delete}' is not a deletable category.", file=sys.stderr)
        print("", file=sys.stderr)
        print("Allowed categories:", file=sys.stderr)
        for name in sorted(DELETE_CATEGORIES):
            print(f"  {name:<9} {DELETE_CATEGORIES[name]}", file=sys.stderr)
        print("", file=sys.stderr)
        print("Report-only (never deletable by this tool): duplicates, orphans,",
              file=sys.stderr)
        print("near-duplicates, large files, selfcheck snapshots.", file=sys.stderr)
        return 2

    print(f"Scanning {ROOT} …")
    data = build_report(ROOT)
    report = render_report(data)
    REPORT_PATH.write_text(report, encoding="utf-8")
    print(f"Report written to {REPORT_PATH.relative_to(ROOT)}")

    if args.show:
        print()
        print(report)

    if not args.delete:
        print()
        print("Nothing was deleted (no --delete category given).")
        print("To act on the safe categories:")
        for name in sorted(DELETE_CATEGORIES):
            print(f"    python tools/organize.py --delete {name}")
        return 0

    category = args.delete
    rels = items_for_category(data, category)

    print()
    print("=" * 70)
    print(f"DELETE CATEGORY: {category}  —  {DELETE_CATEGORIES[category]}")
    print("=" * 70)
    if not rels:
        print("Nothing to delete in this category.")
        return 0

    for rel in rels:
        print(f"  {rel}")
    print()
    print(f"{len(rels)} item(s) would be removed.")

    if not args.yes:
        try:
            answer = input(f"Delete these {len(rels)} items? [y/N] ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            print("Aborted. Nothing was deleted.")
            return 0
        if answer not in ("y", "yes"):
            print("Aborted. Nothing was deleted.")
            return 0

    removed, freed, errors = delete_items(ROOT, rels)

    print()
    print(f"Removed {removed} item(s), freed about {human_size(freed)}.")
    if errors:
        print(f"{len(errors)} item(s) were skipped:")
        for e in errors:
            print(f"  {e}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
