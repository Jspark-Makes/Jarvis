"""Duplicate Finder: hash-based, review-only.

THE DESIGN THAT MATTERS
    A file is only a duplicate of another file when the CONTENT matches, so the
    comparison is a SHA-256 of the bytes. Hashing every file on a drive is
    wasteful, so the work is staged:

        1. group by exact size          (files with unique sizes are skipped)
        2. among same-size groups, hash the first 64 KiB
        3. hash the whole file only for groups that survived step 2

    This is the standard shortcut and it is exact: two files with equal length
    and equal full hash are identical with cryptographic confidence.

NEVER DELETES
    The spec is explicit, and so is this module: it returns KEEPER/DUPLICATE
    groups and nothing else. Deletion, if ever added, goes through
    `file_recycle` at Level 2 with a UI token — not through this module.
"""

from __future__ import annotations

import hashlib
import os
import time
from collections import defaultdict
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from jarvis_core.tools.disk import default_excludes
from jarvis_core.tools.sysinfo import human_bytes

_PARTIAL = 64 * 1024
_MAX_FILES = 200_000


def _hash_file(path: Path, limit: Optional[int] = None) -> Optional[str]:
    h = hashlib.sha256()
    remaining = limit
    try:
        with open(path, "rb") as fh:
            while True:
                chunk_size = 1 << 20 if remaining is None else min(1 << 20, remaining)
                if chunk_size <= 0:
                    break
                block = fh.read(chunk_size)
                if not block:
                    break
                h.update(block)
                if remaining is not None:
                    remaining -= len(block)
    except OSError:
        return None
    return h.hexdigest()


def find_duplicates(root: str | Path, *, min_size: int = 1024,
                    should_stop: Optional[Callable[[], bool]] = None,
                    progress: Optional[Callable[[dict[str, Any]], None]] = None,
                    max_files: int = _MAX_FILES) -> dict[str, Any]:
    """Return groups of identical files under `root`.

    Each group: {"hash", "size_bytes", "size_human", "keep", "duplicates": [...],
    "wasted_bytes"}. `keep` is the oldest path by mtime (a deterministic,
    explainable rule — NOT a judgement that the others are expendable).
    """
    started = time.perf_counter()
    base = Path(root).expanduser()
    excluded = default_excludes()
    by_size: dict[int, list[Path]] = defaultdict(list)
    seen = 0
    errors = 0

    for dirpath, dirnames, filenames in os.walk(base, onerror=lambda _e: None):
        if should_stop and should_stop():
            break
        here = Path(dirpath)
        if any(_under(here, e) for e in excluded):
            dirnames[:] = []
            continue
        for name in filenames:
            seen += 1
            if seen > max_files:
                break
            full = here / name
            try:
                size = full.stat().st_size
            except OSError:
                errors += 1
                continue
            if size >= min_size:
                by_size[size].append(full)

    candidates = {size: paths for size, paths in by_size.items() if len(paths) > 1}
    partial_groups: dict[tuple[int, str], list[Path]] = defaultdict(list)
    for size, paths in candidates.items():
        for path in paths:
            if should_stop and should_stop():
                break
            digest = _hash_file(path, _PARTIAL)
            if digest:
                partial_groups[(size, digest)].append(path)
        if progress:
            try:
                progress({"stage": "partial", "size": size, "group": len(paths)})
            except Exception:
                pass

    full_groups: dict[tuple[int, str], list[Path]] = defaultdict(list)
    for (size, _partial), paths in partial_groups.items():
        if len(paths) < 2:
            continue
        for path in paths:
            if should_stop and should_stop():
                break
            digest = _hash_file(path)
            if digest:
                full_groups[(size, digest)].append(path)

    groups: list[dict[str, Any]] = []
    for (size, digest), paths in full_groups.items():
        if len(paths) < 2:
            continue
        info = []
        for p in paths:
            try:
                st = p.stat()
                info.append({"path": str(p), "mtime": st.st_mtime})
            except OSError:
                info.append({"path": str(p), "mtime": 0.0})
        info.sort(key=lambda e: (e["mtime"], e["path"]))
        keep, dups = info[0], info[1:]
        groups.append({
            "hash": digest[:16], "size_bytes": size, "size_human": human_bytes(size),
            "keep": keep["path"], "keep_mtime": keep["mtime"],
            "duplicates": [d["path"] for d in dups],
            "copies": len(paths),
            "wasted_bytes": size * (len(paths) - 1),
            "wasted_human": human_bytes(size * (len(paths) - 1)),
        })

    groups.sort(key=lambda g: g["wasted_bytes"], reverse=True)
    wasted = sum(g["wasted_bytes"] for g in groups)
    return {
        "ok": True,
        "root": str(base),
        "files_scanned": min(seen, max_files),
        "truncated": seen > max_files,
        "errors": errors,
        "groups": groups[:500],
        "group_count": len(groups),
        "wasted_bytes": wasted,
        "wasted_human": human_bytes(wasted),
        "seconds": round(time.perf_counter() - started, 2),
    }


def _under(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except (ValueError, OSError):
        return False


def summary_text(result: dict[str, Any]) -> str:
    if not result.get("ok"):
        return f"Duplicate scan failed: {result.get('error')}"
    n = result["group_count"]
    if not n:
        return (f"No duplicates found among {result['files_scanned']:,} files "
                f"({result['seconds']}s).")
    return (f"{n} duplicate group(s), {result['wasted_human']} duplicated across "
            f"{result['files_scanned']:,} files ({result['seconds']}s). "
            "Review them in Duplicate Finder — nothing is deleted automatically.")


def paths_in(groups: Iterable[dict[str, Any]], *, include_keepers: bool = False
             ) -> list[str]:
    """Flatten groups to paths, for a review list. Keepers are opt-in."""
    out: list[str] = []
    for g in groups:
        if include_keepers:
            out.append(g["keep"])
        out.extend(g["duplicates"])
    return out
