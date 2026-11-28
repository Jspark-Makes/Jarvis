"""Safe disk-map queries, background indexing, and confirmed cleanup actions.

The disk index owns scanning and cache refreshes; this module validates paths
and exposes read-only queries plus explicitly confirmed cleanup operations.
Scan failures are returned as structured errors and never trigger a deletion.
"""

from __future__ import annotations

import fnmatch
import json
import logging
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from core import confirm, disk_index
from core.disk_index import Node, human

log = logging.getLogger(__name__)
_CLEAN_TARGETS = {"temp", "cache", "logs", "thumbs"}
_MAX_RESULTS = 200
_MAX_SCAN_AGE = 60 * 60
_DEFAULT_DRIVE = "C:\\" if os.name == "nt" else str(Path.home())


def _drive_path(drive: str) -> Path:
    if os.name != "nt" and str(drive).strip().casefold() in {
        "c:", "c:\\", "c:/"
    }:
        drive = str(Path.home())
    root = Path(disk_index._drive_root(drive))
    if not any(root == allowed or allowed in root.parents
               for allowed in _allowed_roots()):
        raise ValueError("Drive is outside the allowed locations")
    return root


def _allowed_roots() -> tuple[Path, ...]:
    home = Path.home().resolve()
    if os.name == "nt":
        roots = []
        for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
            candidate = Path(f"{letter}:\\")
            if candidate.exists():
                roots.append(candidate.resolve())
        return (home, *roots)
    return (home, Path("/"), Path("/home"), Path("/tmp"), Path("/var/tmp"))


def _safe_path(value: str) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("A non-empty path is required")
    raw = Path(value.strip()).expanduser()
    resolved = raw.resolve(strict=True)
    if ".." in raw.parts:
        raise ValueError("Parent-directory path segments are not allowed")
    if not any(resolved == root or root in resolved.parents for root in _allowed_roots()):
        raise ValueError("Path is outside the allowed locations")
    cursor = resolved
    while cursor != cursor.parent:
        if cursor.is_symlink():
            target = cursor.resolve(strict=True)
            if not any(target == root or root in target.parents for root in _allowed_roots()):
                raise ValueError("Path resolves through a symlink outside allowed locations")
        cursor = cursor.parent
    return resolved


def _walk(node: Node):
    yield node
    for child in node.children:
        yield from _walk(child)


def _treemap_nodes(children: list[Node], *, limit: int = 80) -> list[dict[str, Any]]:
    ordered = sorted(children, key=lambda child: child.size, reverse=True)
    visible = ordered[:limit]
    rows = [
        {"name": child.name, "path": child.path, "size": child.size,
         "is_dir": child.is_dir, "ext": child.ext}
        for child in visible if child.size > 0
    ]
    omitted = ordered[limit:]
    omitted_size = sum(child.size for child in omitted)
    if omitted_size:
        rows.append({
            "name": f"Other items ({len(omitted)})",
            "path": "",
            "size": omitted_size,
            "is_dir": False,
            "ext": "",
        })
    return rows


def _node_for(drive: str, *, refresh: bool = False,
              on_refresh=None) -> Node:
    age = 0 if refresh else _MAX_SCAN_AGE
    return disk_index.load_or_scan(drive, max_age_s=age, on_refresh=on_refresh)


def _capacity(drive: str) -> tuple[int, int]:
    try:
        usage = shutil.disk_usage(_drive_path(drive))
        return int(usage.total), int(usage.free)
    except OSError:
        log.info("Could not read capacity for %s", drive, exc_info=True)
        return 0, 0


def scan(drive: str = _DEFAULT_DRIVE, force: bool = False) -> str:
    """Start a background scan or refresh, returning its current state."""
    try:
        root = _drive_path(drive)
        if not root.exists() or not root.is_dir():
            return f"error: drive or directory does not exist: {root}"
        node = _node_for(str(root), refresh=force)
        if node.partial and node.n_files == 0 and node.n_dirs == 0:
            return "scanning"
        cached = disk_index._read_cache(str(root))
        if cached is None:
            return "scanning"
        _, scanned_at = cached
        if node.partial or force or time.time() - scanned_at > _MAX_SCAN_AGE:
            return "scanning"
        return "cached"
    except Exception as exc:
        log.exception("Disk scan request failed for %s", drive)
        return f"error: {exc}"


def summary(drive: str = _DEFAULT_DRIVE) -> dict[str, Any]:
    """Return indexed size, file counts, volume capacity, and scan timestamp."""
    try:
        root = _drive_path(drive)
        node = _node_for(str(root))
        cache = disk_index._read_cache(str(root))
        scanned_at = cache[1] if cache else 0.0
        total, free = _capacity(str(root))
        used = node.size
        return {
            "drive": str(root),
            "size": used,
            "n_files": node.n_files,
            "n_dirs": node.n_dirs,
            "total": total,
            "free": free,
            "pct_used": round((total - free) * 100 / total, 2) if total else 0.0,
            "scanned_at": scanned_at,
            "partial": node.partial or cache is None,
            "refreshing": False,
        }
    except Exception as exc:
        log.exception("Could not summarize disk %s", drive)
        return {"error": str(exc)}


def largest(drive: str = _DEFAULT_DRIVE, n: int = 50,
            min_size_mb: float = 0) -> list[dict[str, Any]] | dict[str, str]:
    """Return the largest indexed files, optionally filtered by minimum size."""
    try:
        minimum = max(0, int(float(min_size_mb) * 1024 * 1024))
        limit = max(1, min(int(n), _MAX_RESULTS))
        node = _node_for(drive)
        rows = [
            {"name": item.name, "path": item.path, "size": item.size, "ext": item.ext}
            for item in _walk(node)
            if not item.is_dir and item.size >= minimum
        ]
        rows.sort(key=lambda item: item["size"], reverse=True)
        return rows[:limit]
    except Exception as exc:
        log.exception("Could not list largest files on %s", drive)
        return {"error": str(exc)}


def by_type(drive: str = _DEFAULT_DRIVE, top: int = 20) -> dict[str, Any]:
    """Group indexed files by extension with counts and total bytes."""
    try:
        groups: dict[str, dict[str, int]] = {}
        for item in _walk(_node_for(drive)):
            if item.is_dir:
                continue
            ext = item.ext or "(none)"
            row = groups.setdefault(ext, {"count": 0, "bytes": 0})
            row["count"] += 1
            row["bytes"] += item.size
        ordered = sorted(groups.items(), key=lambda pair: pair[1]["bytes"], reverse=True)
        return dict(ordered[:max(1, min(int(top), _MAX_RESULTS))])
    except Exception as exc:
        log.exception("Could not group disk usage by type for %s", drive)
        return {"error": str(exc)}


def find(drive: str = _DEFAULT_DRIVE, pattern: str = "*",
         limit: int = 200) -> list[dict[str, Any]] | dict[str, str]:
    """Match cached file and directory names with a case-insensitive glob."""
    try:
        expression = str(pattern or "*").casefold()
        count = max(1, min(int(limit), _MAX_RESULTS))
        matches = []
        for item in _walk(_node_for(drive)):
            if fnmatch.fnmatchcase(item.name.casefold(), expression):
                matches.append({
                    "name": item.name, "path": item.path, "size": item.size,
                    "is_dir": item.is_dir, "ext": item.ext,
                })
        matches.sort(key=lambda row: row["size"], reverse=True)
        return matches[:count]
    except Exception as exc:
        log.exception("Could not find %r in disk index %s", pattern, drive)
        return {"error": str(exc)}


def reveal(path: str) -> str:
    """Open the file manager at an allow-listed file or directory."""
    try:
        target = _safe_path(path)
        if sys.platform == "win32":
            subprocess.Popen(["explorer", f"/select,{target}"])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", str(target)])
        else:
            subprocess.Popen(["xdg-open", str(target if target.is_dir() else target.parent)])
        return f"Opened {target.name or target} in the file manager."
    except Exception as exc:
        log.exception("Could not reveal disk path %r", path)
        return f"error: {exc}"


def open_folder(path: str) -> str:
    """Open an allow-listed folder in the operating-system file manager."""
    try:
        target = _safe_path(path)
        folder = target if target.is_dir() else target.parent
        if sys.platform == "win32":
            subprocess.Popen(["explorer", str(folder)])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(folder)])
        else:
            subprocess.Popen(["xdg-open", str(folder)])
        return f"Opened folder {folder}."
    except Exception as exc:
        log.exception("Could not open disk folder %r", path)
        return f"error: {exc}"


def _clean_paths(target: str) -> list[Path]:
    home = Path.home()
    local = Path(os.environ.get("LOCALAPPDATA", home / "AppData" / "Local"))
    if target == "temp":
        if os.name == "nt":
            return [(local / "Temp").resolve()]
        if sys.platform == "darwin":
            return [Path(os.environ.get("TMPDIR", "/tmp")).resolve()]
        return [Path("/tmp")]
    if target == "cache":
        if os.name == "nt":
            return [(local / "Microsoft" / "Windows" / "INetCache").resolve()]
        if sys.platform == "darwin":
            return [(home / "Library" / "Caches").resolve()]
        return [(home / ".cache").resolve()]
    if target == "logs":
        return [(home / ".jarvis" / "logs").resolve()]
    if target == "thumbs":
        if os.name == "nt":
            return [(local / "Microsoft" / "Windows" / "Explorer").resolve()]
        if sys.platform == "darwin":
            return [(home / "Library" / "Caches" / "com.apple.QuickLook.thumbnailcache").resolve()]
        return [(home / ".cache" / "thumbnails").resolve()]
    return []


def clean(target: str) -> str:
    """Ask the user to confirm cleanup of a fixed, named location."""
    name = str(target or "").strip().casefold()
    if name not in _CLEAN_TARGETS:
        return "error: target must be one of temp, cache, logs, or thumbs"
    paths = _clean_paths(name)
    allowed = _allowed_roots()
    if any(not any(path == root or root in path.parents for root in allowed)
           for path in paths):
        return "error: cleanup target is outside the allowed locations"

    def perform() -> str:
        from core.undo import register_irreversible

        register_irreversible(f"disk cleanup: {name}")
        removed = 0
        for directory in paths:
            if not directory.exists():
                continue
            try:
                children = list(directory.iterdir())
            except OSError as exc:
                log.warning("Cannot list cleanup directory %s", directory, exc_info=True)
                continue
            if name == "thumbs" and os.name == "nt":
                children = [
                    child for child in children
                    if child.name.casefold().startswith("thumbcache_")
                    and child.suffix.casefold() == ".db"
                ]
            for child in children:
                try:
                    if child.is_symlink():
                        log.warning("Refusing symlink in cleanup directory: %s", child)
                        continue
                    safe_child = _safe_path(str(child))
                    if sys.platform == "linux":
                        stat_result = safe_child.stat()
                        if (safe_child.is_dir()
                                or stat_result.st_uid != os.getuid()
                                or time.time() - stat_result.st_mtime < 24 * 60 * 60):
                            continue
                    if safe_child.is_dir():
                        shutil.rmtree(safe_child)
                    else:
                        safe_child.unlink()
                    removed += 1
                except OSError:
                    log.warning("Could not remove cleanup item %s", child, exc_info=True)
                except ValueError:
                    log.warning("Refusing unsafe cleanup item %s", child)
        return f"Removed {removed} items from {name}."

    return confirm.request(
        f"disk_clean_{name}",
        f"Clean {name}?",
        f"Remove items in the fixed {name} location? This cannot be undone.",
        perform,
    )


def empty_recycle_bin(drive: str = _DEFAULT_DRIVE) -> str:
    """Request confirmation before emptying the operating-system recycle bin."""
    try:
        root = _drive_path(drive)
        if os.name == "nt":
            drive_letter = root.drive.rstrip(":\\/")
            if len(drive_letter) != 1 or not drive_letter.isalpha():
                return "error: a local Windows drive letter is required"
            command = (
                "$ErrorActionPreference='Stop'; "
                f"Clear-RecycleBin -DriveLetter '{drive_letter.upper()}' -Force"
            )
            runner = lambda: subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", command],
                capture_output=True, text=True, timeout=60, check=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        elif sys.platform == "darwin":
            trash = (Path.home() / ".Trash").resolve()
            if not any(trash == allowed or allowed in trash.parents
                       for allowed in _allowed_roots()):
                return "error: trash directory is outside allowed locations"

            def runner():
                for child in trash.iterdir():
                    if child.is_symlink():
                        child.unlink()
                        continue
                    safe = _safe_path(str(child))
                    shutil.rmtree(safe) if safe.is_dir() else safe.unlink()
                return None
        else:
            gio = shutil.which("gio")
            if not gio:
                return "error: gio is required to safely empty the recycle bin"
            runner = lambda: subprocess.run(
                [gio, "trash", "--empty"], capture_output=True, text=True,
                timeout=60, check=True,
            )

        def perform() -> str:
            try:
                from core.undo import register_irreversible

                register_irreversible(f"empty recycle bin: {root}")
                result = runner()
                detail = getattr(result, "stderr", "") or getattr(result, "stdout", "")
                if result is not None and result.returncode:
                    raise RuntimeError(detail.strip() or "Recycle-bin command failed")
                return "Recycle bin emptied."
            except Exception as exc:
                log.exception("Could not empty recycle bin for %s", drive)
                return f"error: {exc}"

        return confirm.request(
            "disk_empty_recycle_bin",
            "Empty recycle bin?",
            f"Empty the recycle bin for {root}? This cannot be undone.",
            perform,
        )
    except Exception as exc:
        log.exception("Could not prepare recycle-bin cleanup for %s", drive)
        return f"error: {exc}"


def refresh(drive: str = _DEFAULT_DRIVE) -> str:
    """Start an asynchronous forced refresh of a drive index."""
    return scan(drive, force=True)


def build_panel_payload(tree: Node | dict, drive: str) -> dict[str, Any]:
    """Build the complete JSON-safe HUD payload from a scanned tree."""
    node = tree if isinstance(tree, Node) else Node.from_dict(tree)
    capacity, free = _capacity(drive)
    groups: dict[str, dict[str, int]] = {}
    files = []
    for item in _walk(node):
        if item.is_dir:
            continue
        ext = item.ext or "(none)"
        group = groups.setdefault(ext, {"count": 0, "bytes": 0})
        group["count"] += 1
        group["bytes"] += item.size
        files.append({"name": item.name, "path": item.path, "size": item.size,
                      "ext": item.ext})
    files.sort(key=lambda row: row["size"], reverse=True)
    cache = disk_index._read_cache(drive)
    scanned_at = cache[1] if cache else 0.0
    return {
        "drive": str(drive),
        "total": node.size,
        "capacity": capacity,
        "free": free,
        "files": node.n_files,
        "dirs": node.n_dirs,
        "partial": node.partial or cache is None,
        "scanned_at": scanned_at,
        "nodes": _treemap_nodes(node.children),
        "types": [
            {"ext": ext, **values}
            for ext, values in sorted(groups.items(), key=lambda pair: pair[1]["bytes"],
                                      reverse=True)[:20]
        ],
        "largest": files[:50],
    }


def folder_payload(drive: str, path: str) -> dict[str, Any]:
    """Return cached child rectangles for a folder without walking the disk."""
    try:
        target = _safe_path(path)
        root = _node_for(drive)
        indexed = next((item for item in _walk(root)
                        if Path(item.path).resolve() == target), None)
        if indexed is None or not indexed.is_dir:
            return {"error": "Folder is not present in the cached disk index"}
        payload = build_panel_payload(root, drive)
        payload["nodes"] = _treemap_nodes(indexed.children)
        payload["breadcrumb"] = [
            part for part in target.parts if part not in (target.anchor, "\\")
        ]
        payload["current_path"] = str(target)
        payload["is_root"] = target == _drive_path(drive)
        return payload
    except Exception as exc:
        log.exception("Could not open indexed disk folder %r", path)
        return {"error": str(exc)}


def _tree_summary(node: Node) -> tuple:
    """A cheap identity for a scanned tree: size and entry counts at the root."""
    return (int(node.size), int(node.n_files), int(node.n_dirs), bool(node.partial))


def _push_panel(drive: str, player=None, force_scan: bool = False) -> None:
    """Show cached panel data immediately and push fresh data after scanning."""
    if player is None:
        return
    try:
        root = str(_drive_path(drive))
        player.show_panel("diskmap")

        def push(node: Node) -> None:
            try:
                payload = build_panel_payload(node, root)
                player.eval_js("window.pySetDiskMap(" + json.dumps(payload) + ");")
            except Exception:
                log.exception("Could not update Disk Map panel for %s", root)

        previous_cache = disk_index._read_cache(root)
        node = disk_index.load_or_scan(
            root,
            max_age_s=0 if force_scan else _MAX_SCAN_AGE,
            on_refresh=push,
        )
        cache = disk_index._read_cache(root)
        # Decide by CONTENT, not by timestamp. Scans are cheap, so the callback
        # above can complete before `_read_cache` is called again: previous and
        # cache are then the SAME snapshot (scanned_at equal) and the fresh tree
        # was silently dropped in favour of the stale one. Windows' "system
        # clock same as current time" granularity also makes two genuinely
        # different scans share a timestamp. A summary is enough to tell them
        # apart, and it cannot mistake two different trees for one.
        refreshed_during_open = (
            cache is not None and previous_cache is not None
            and _tree_summary(cache[0]) != _tree_summary(previous_cache[0])
        )
        if refreshed_during_open or (cache is not None and previous_cache is None):
            node = cache[0]
        payload = build_panel_payload(node, root)
        refresh_requested = force_scan or previous_cache is None or (
            previous_cache is not None and (
                previous_cache[0].partial
                or time.time() - previous_cache[1] > _MAX_SCAN_AGE
            )
        )
        payload["refreshing"] = bool(
            node.partial
            or cache is None
            or (cache is not None and time.time() - cache[1] > _MAX_SCAN_AGE)
            or (refresh_requested and not refreshed_during_open)
        )
        player.eval_js("window.pySetDiskMap(" + json.dumps(payload) + ");")
    except Exception as exc:
        log.exception("Could not open Disk Map panel for %s", drive)
        try:
            player.eval_js("window.pySetDiskMap(" + json.dumps({"error": str(exc)}) + ");")
        except Exception:
            log.exception("Could not show Disk Map error for %s", drive)


def run(parameters: dict, player=None, session_memory=None) -> str | dict:
    """Dispatch a model request to a safe disk-map operation."""
    params = parameters if isinstance(parameters, dict) else {}
    action = str(params.get("action") or params.get("op") or "summary").strip().lower()
    drive = str(params.get("drive") or _DEFAULT_DRIVE).strip() or _DEFAULT_DRIVE
    target = str(params.get("target") or params.get("path") or "").strip()
    try:
        if action in ("scan", "refresh"):
            result = scan(drive, force=action == "refresh" or bool(params.get("force")))
            if player is not None:
                _push_panel(
                    drive,
                    player,
                    force_scan=action == "refresh" or bool(params.get("force")),
                )
            return result
        if action in ("open", "show", "panel"):
            _push_panel(drive, player)
            return f"Opening the disk map for {drive}."
        if action in ("largest", "biggest", "top"):
            rows = largest(drive, int(params.get("n", 50)),
                           float(params.get("min_size_mb", 0)))
            if player is not None:
                _push_panel(drive, player)
            return rows
        if action in ("types", "by_type", "categories"):
            rows = by_type(drive, int(params.get("top", 20)))
            if player is not None:
                _push_panel(drive, player)
            return rows
        if action == "find":
            return find(drive, str(params.get("pattern") or target or "*"),
                        int(params.get("limit", params.get("n", 200))))
        if action == "summary":
            return summary(drive)
        if action in ("reveal", "open_folder"):
            return reveal(target) if action == "reveal" else open_folder(target)
        if action in ("clean", "cleanup"):
            return clean(target)
        if action in ("empty_recycle_bin", "empty_trash"):
            return empty_recycle_bin(drive)
        return {"error": f"Unknown disk-map operation: {action}"}
    except Exception as exc:
        log.exception("Disk-map operation %s failed", action)
        return {"error": str(exc)}
