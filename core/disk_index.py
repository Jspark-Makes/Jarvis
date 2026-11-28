"""Filesystem scanner and bounded JSON cache for the Disk Map.

The index owns its per-drive cache and refresh workers; callers receive an
immutable-in-practice Node tree and may request refresh completion callbacks.
Unreadable entries are skipped, corrupt caches are discarded, and interrupted
or partially unavailable drives produce a partial tree instead of stopping the
application.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

log = logging.getLogger(__name__)

INDEX_DIR = Path.home() / ".jarvis" / "disk_index"
_CACHE_VERSION = 1
_EXCLUDE_FILES = {
    "pagefile.sys",
    "hiberfil.sys",
    "swapfile.sys",
}
_EXCLUDE_DIRS = {
    "$recycle.bin",
    "system volume information",
}
_refresh_lock = threading.Lock()
_refreshes: dict[str, threading.Thread] = {}
_refresh_callbacks: dict[str, list[Callable[[Node], None]]] = {}


@dataclass
class Node:
    """One file or directory in a disk snapshot, with sizes measured in bytes."""

    name: str
    path: str
    size: int = 0
    is_dir: bool = False
    ext: str = ""
    children: list[Node] = field(default_factory=list)
    n_files: int = 0
    n_dirs: int = 0
    partial: bool = False

    def to_dict(self) -> dict:
        """Return the JSON-compatible recursive representation of this node."""
        return {
            "name": self.name,
            "path": self.path,
            "size": self.size,
            "is_dir": self.is_dir,
            "ext": self.ext,
            "children": [child.to_dict() for child in self.children],
            "n_files": self.n_files,
            "n_dirs": self.n_dirs,
            "partial": self.partial,
        }

    @classmethod
    def from_dict(cls, data: dict) -> Node:
        """Build a node from a cache record, rejecting malformed tree shapes."""
        if not isinstance(data, dict):
            raise ValueError("Disk index node must be an object")
        children = data.get("children", [])
        if not isinstance(children, list):
            raise ValueError("Disk index children must be a list")
        return cls(
            name=str(data.get("name", "")),
            path=str(data.get("path", "")),
            size=max(0, int(data.get("size", 0))),
            is_dir=bool(data.get("is_dir", False)),
            ext=str(data.get("ext", "")),
            children=[cls.from_dict(child) for child in children],
            n_files=max(0, int(data.get("n_files", 0))),
            n_dirs=max(0, int(data.get("n_dirs", 0))),
            partial=bool(data.get("partial", False)),
        )


def _drive_root(drive: str) -> Path:
    if not isinstance(drive, str) or not drive.strip():
        raise ValueError("Drive must be a non-empty path")
    raw = drive.strip()
    if raw.lower() == "home":
        return Path.home().resolve()
    if os.name == "nt" and re.fullmatch(r"[A-Za-z]:[\\/]*", raw):
        raw = f"{raw[0].upper()}:\\"
    return Path(raw).expanduser().resolve()


def _cache_key(drive: str) -> str:
    raw = drive.strip()
    if raw.lower() == "home":
        raw = "home"
    elif re.fullmatch(r"[A-Za-z]:[\\/]*", raw):
        raw = raw[0].upper()
    else:
        raw = raw.replace("\\", "_").replace("/", "_")
        raw = raw.strip("_") or "root"
    return re.sub(r"[^A-Za-z0-9_.-]", "_", raw)


def cache_path(drive: str) -> Path:
    """Return the cache file for a drive without creating directories."""
    return INDEX_DIR / f"{_cache_key(drive)}.json"


def _read_cache(drive: str) -> tuple[Node, float] | None:
    path = cache_path(drive)
    try:
        with path.open("r", encoding="utf-8") as stream:
            payload = json.load(stream)
        if not isinstance(payload, dict) or payload.get("version") != _CACHE_VERSION:
            raise ValueError("Unsupported disk index cache version")
        if payload.get("drive") != str(_drive_root(drive)):
            raise ValueError("Disk index cache belongs to a different drive")
        node = Node.from_dict(payload["root"])
        return node, float(payload["scanned_at"])
    except FileNotFoundError:
        return None
    except (OSError, UnicodeError, ValueError, TypeError, KeyError,
            json.JSONDecodeError, RecursionError):
        log.warning("Discarding corrupt disk index cache %s", path, exc_info=True)
        try:
            path.unlink(missing_ok=True)
        except OSError:
            log.warning("Could not remove corrupt disk index cache %s", path, exc_info=True)
        return None


def save_cache(drive: str, node: Node) -> Path:
    """Atomically save a scan result and return the cache path."""
    path = cache_path(drive)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": _CACHE_VERSION,
        "drive": str(_drive_root(drive)),
        "scanned_at": time.time(),
        "partial": node.partial,
        "root": node.to_dict(),
    }
    temporary = path.with_name(path.name + ".tmp")
    try:
        with temporary.open("w", encoding="utf-8", newline="\n") as stream:
            json.dump(payload, stream, ensure_ascii=True, separators=(",", ":"))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except Exception:
        log.exception("Could not write disk index cache %s", path)
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            log.warning("Could not remove incomplete disk index cache %s", temporary,
                        exc_info=True)
        raise
    return path


def scan(
    root: str,
    *,
    progress_cb: Callable[[Node, int, int], None] | None = None,
    cancel: threading.Event | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> Node:
    """Scan a drive recursively, skipping unreadable entries and symlinks.

    The optional ``cancel_check`` keeps compatibility with earlier callers.
    File identities are de-duplicated before their size/count is added.
    """
    drive_root = _drive_root(root)
    if not drive_root.exists():
        raise FileNotFoundError(f"Drive or directory does not exist: {drive_root}")
    if not drive_root.is_dir():
        raise NotADirectoryError(f"Drive or directory is not a directory: {drive_root}")

    display_root = str(drive_root)
    root_name = drive_root.name or display_root
    result = Node(name=root_name, path=display_root, is_dir=True)
    seen: set[tuple[int, int]] = set()
    files_seen = 0
    bytes_seen = 0

    def cancelled() -> bool:
        return (cancel is not None and cancel.is_set()) or (
            cancel_check is not None and cancel_check()
        )

    def walk(directory: Node) -> None:
        nonlocal files_seen, bytes_seen
        if cancelled():
            directory.partial = True
            return

        try:
            with os.scandir(directory.path) as entries:
                for entry in entries:
                    if cancelled():
                        directory.partial = True
                        return
                    lowered = entry.name.casefold()
                    try:
                        if os.name == "nt":
                            stat_result = os.stat(entry.path, follow_symlinks=False)
                        else:
                            stat_result = entry.stat(follow_symlinks=False)
                        is_dir = entry.is_dir(follow_symlinks=False)
                    except OSError:
                        log.debug("Skipping unreadable disk entry %s", entry.path,
                                  exc_info=True)
                        continue
                    if entry.is_symlink() or (
                        int(getattr(stat_result, "st_file_attributes", 0)) & 0x400
                    ):
                        continue

                    identity = (int(stat_result.st_dev), int(stat_result.st_ino))
                    if identity != (0, 0) and identity in seen:
                        continue
                    if identity != (0, 0):
                        seen.add(identity)

                    if is_dir:
                        if lowered in _EXCLUDE_DIRS:
                            continue
                        child = Node(name=entry.name, path=entry.path, is_dir=True)
                        directory.children.append(child)
                        try:
                            walk(child)
                        except OSError:
                            child.partial = True
                            log.debug("Drive entry became unavailable during scan: %s",
                                      entry.path, exc_info=True)
                        directory.size += child.size
                        directory.n_files += child.n_files
                        directory.n_dirs += child.n_dirs + 1
                        directory.partial = directory.partial or child.partial
                    else:
                        if lowered in _EXCLUDE_FILES:
                            continue
                        size = max(0, int(stat_result.st_size))
                        ext = Path(entry.name).suffix.lower().lstrip(".")
                        directory.children.append(
                            Node(name=entry.name, path=entry.path, size=size, ext=ext)
                        )
                        directory.size += size
                        directory.n_files += 1
                        files_seen += 1
                        bytes_seen += size
                        if progress_cb is not None and files_seen % 5000 == 0:
                            progress_cb(directory, files_seen, bytes_seen)
        except (PermissionError, FileNotFoundError, NotADirectoryError, OSError):
            directory.partial = True
            log.debug("Skipping inaccessible disk directory %s", directory.path,
                      exc_info=True)

    walk(result)
    return result


def _start_refresh(
    drive: str,
    on_refresh: Callable[[Node], None] | None,
) -> None:
    key = str(cache_path(drive).resolve())
    with _refresh_lock:
        existing = _refreshes.get(key)
        if existing is not None and existing.is_alive():
            if on_refresh is not None:
                _refresh_callbacks.setdefault(key, []).append(on_refresh)
            return

        def refresh_worker() -> None:
            try:
                node = scan(drive)
            except Exception:
                log.exception("Background disk index refresh failed for %s", drive)
                with _refresh_lock:
                    _refresh_callbacks.pop(key, None)
                return
            try:
                save_cache(drive, node)
                with _refresh_lock:
                    callbacks = _refresh_callbacks.pop(key, [])
                for callback in callbacks:
                    try:
                        callback(node)
                    except Exception:
                        log.exception("Disk index refresh callback failed for %s", drive)
            except Exception:
                log.exception("Background disk index refresh failed for %s", drive)
            finally:
                with _refresh_lock:
                    _refreshes.pop(key, None)

        thread = threading.Thread(
            target=refresh_worker,
            name=f"disk-index-{_cache_key(drive)}",
            daemon=True,
        )
        _refresh_callbacks[key] = [on_refresh] if on_refresh is not None else []
        _refreshes[key] = thread
        thread.start()


def load_or_scan(
    drive: str,
    *,
    max_age_s: int = 3600,
    on_refresh: Callable[[Node], None] | None = None,
) -> Node:
    """Return the cached tree immediately and refresh stale/missing data.

    A missing cache returns an empty root while its first scan runs. Supply
    ``on_refresh`` to receive the completed fresh tree from the worker thread.
    A fresh cache is returned directly without starting a worker.
    """
    root = _drive_root(drive)
    if not root.exists():
        raise FileNotFoundError(f"Drive or directory does not exist: {root}")
    cached = _read_cache(drive)
    if cached is not None:
        node, scanned_at = cached
        if not node.partial and time.time() - scanned_at <= max(0, max_age_s):
            return node
        _start_refresh(drive, on_refresh)
        return node

    placeholder = Node(name=root.name or str(root), path=str(root), is_dir=True,
                       partial=True)
    _start_refresh(drive, on_refresh)
    return placeholder


def human(n: int) -> str:
    """Convert a byte count to a compact display string."""
    value = float(max(0, int(n or 0)))
    for unit in ("B", "KB", "MB", "GB", "TB", "PB"):
        if value < 1024 or unit == "PB":
            return f"{int(value)} B" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value} PB"
