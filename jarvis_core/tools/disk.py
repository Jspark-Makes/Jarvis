"""Disk Analyzer: where the space went, and what is big.

DESIGN NOTES
    * Scanning a drive is I/O-bound and slow; every scan takes a `should_stop`
      callback so the UI's Cancel button actually stops it.
    * Symlinks/junctions are NOT followed. One junction loop ("Application Data"
      -> itself on older Windows) can otherwise make a scan run forever.
    * Protected system trees are excluded from results (they are not the user's
      space, and deleting anything there is refused by the safety layer anyway).
    * Errors are counted, not raised: `Access denied` on a few system folders is
      normal and must not abort a 500 GB scan.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from jarvis_core.tools.sysinfo import human_bytes

_MAX_FILES = 500_000          # hard stop; keeps a runaway scan bounded
_MAX_LARGEST = 300


@dataclass
class ScanResult:
    root: str
    files: int = 0
    dirs: int = 0
    total_bytes: int = 0
    errors: int = 0
    truncated: bool = False
    stopped: bool = False
    seconds: float = 0.0
    largest: list[dict[str, Any]] = field(default_factory=list)
    _seen: int = 0


def _is_excluded(path: Path, excluded: Iterable[Path]) -> bool:
    for root in excluded:
        try:
            path.relative_to(root)
            return True
        except ValueError:
            continue
    return False


def default_excludes() -> list[Path]:
    """Trees that are never counted as the user's recoverable space."""
    candidates = [os.environ.get("WINDIR", r"C:\Windows"),
                  r"C:\$Recycle.Bin", r"C:\System Volume Information"]
    out: list[Path] = []
    for c in candidates:
        if not c:
            continue
        p = Path(c)
        if p.exists():
            out.append(p.resolve())
    return out


def scan(root: str | Path, *, max_files: int = _MAX_FILES,
         follow_links: bool = False,
         should_stop: Optional[Callable[[], bool]] = None,
         progress: Optional[Callable[[dict[str, Any]], None]] = None,
         exclude: Optional[Iterable[str | Path]] = None,
         include_excluded: bool = False) -> ScanResult:
    """Walk `root` and collect sizes plus the largest files.

    Callers on the UI thread must NOT call this directly — it blocks. The
    service layer runs it on the task pool and forwards `progress` to the page.
    """
    started = time.perf_counter()
    root_path = Path(root).expanduser()
    result = ScanResult(root=str(root_path))
    try:
        excluded = [] if include_excluded else [
            Path(e).resolve() for e in (exclude if exclude is not None else default_excludes())]
    except Exception:
        excluded = []

    for dirpath, dirnames, filenames in os.walk(root_path, followlinks=follow_links,
                                                onerror=lambda _e: None):
        if should_stop and should_stop():
            result.stopped = True
            break
        here = Path(dirpath)
        if _is_excluded(here, excluded):
            dirnames[:] = []
            continue
        result.dirs += 1
        for name in filenames:
            result._seen += 1
            if result._seen > max_files:
                result.truncated = True
                break
            full = here / name
            try:
                stat = full.stat()
            except OSError:
                result.errors += 1
                continue
            result.files += 1
            result.total_bytes += stat.st_size
            result.largest.append({"path": str(full), "size": stat.st_size,
                                   "mtime": stat.st_mtime})
            if len(result.largest) > _MAX_LARGEST * 2:
                result.largest.sort(key=lambda f: f["size"], reverse=True)
                del result.largest[_MAX_LARGEST:]
        if result.truncated:
            break
        if progress and result.dirs % 500 == 0:
            try:
                progress({"dirs": result.dirs, "files": result.files,
                          "bytes": result.total_bytes, "current": str(here)})
            except Exception:
                pass

    result.largest.sort(key=lambda f: f["size"], reverse=True)
    del result.largest[_MAX_LARGEST:]
    result.seconds = round(time.perf_counter() - started, 2)
    return result


def folder_sizes(root: str | Path, *, depth: int = 1,
                 should_stop: Optional[Callable[[], bool]] = None) -> list[dict[str, Any]]:
    """Size of each top-level child of `root`, largest first.

    This is the treemap's data: one level, because a full recursive breakdown
    of a 500 GB drive is the `scan` above and takes minutes.
    """
    base = Path(root).expanduser()
    out: list[dict[str, Any]] = []
    try:
        children = list(base.iterdir())
    except OSError as exc:
        return [{"name": str(base), "bytes": 0, "error": str(exc)}]

    excluded = default_excludes()
    for child in children:
        if should_stop and should_stop():
            break
        try:
            if _is_excluded(child.resolve(), excluded):
                continue
        except OSError:
            continue
        size = 0
        count = 0
        if child.is_dir():
            for dirpath, _dirnames, filenames in os.walk(child, onerror=lambda _e: None):
                if should_stop and should_stop():
                    break
                for name in filenames:
                    try:
                        size += (Path(dirpath) / name).stat().st_size
                        count += 1
                    except OSError:
                        continue
        else:
            try:
                size = child.stat().st_size
                count = 1
            except OSError:
                continue
        out.append({"name": child.name, "path": str(child), "dir": child.is_dir(),
                    "bytes": size, "size_human": human_bytes(size), "files": count})
    out.sort(key=lambda e: e["bytes"], reverse=True)
    return out


def summary_text(result: ScanResult) -> str:
    bits = [f"{human_bytes(result.total_bytes)} in {result.files:,} files "
            f"({result.dirs:,} folders)"]
    if result.truncated:
        bits.append("stopped at the file limit")
    if result.stopped:
        bits.append("cancelled early")
    if result.errors:
        bits.append(f"{result.errors} items unreadable")
    top = result.largest[:3]
    if top:
        bits.append("largest: " + ", ".join(
            f"{Path(f['path']).name} ({human_bytes(f['size'])})" for f in top))
    return "; ".join(bits) + f". Scanned in {result.seconds}s."
