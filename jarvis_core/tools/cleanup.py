"""Smart Cleanup: find reclaimable space, then delete only what the user approved.

THE SAFETY MODEL
    * Targets are a FIXED, NAMED allow-list (temp folders, caches, recycle bin).
      The user does not type paths, and the model cannot supply one: `run()`
      rejects any category it does not know.
    * `preview()` is the only scan; it never deletes.
    * `run()` requires a Level-2 token checked against the exact file list, and
      re-checks every path immediately before deletion (TOCTOU: a file listed
      for cleanup may have been swapped for something else by the time the user
      presses Confirm).
    * Files younger than `MIN_AGE_MINUTES` are skipped: an application writing
      to its temp file right now must not have it pulled out from under it.
    * Approved deletions go to the Recycle Bin (send2trash) when available, so
      "clean up" is reversible from Explorer.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from jarvis_core.safety import guard as default_guard, is_protected
from jarvis_core.tools.sysinfo import human_bytes

MIN_AGE_MINUTES = 30
_MAX_ITEMS_PER_TARGET = 20_000


@dataclass(frozen=True)
class Target:
    key: str
    label: str
    kind: str                 # "dir" | "recycle"
    paths: tuple[str, ...] = ()
    description: str = ""
    caution: str = ""


def _env_paths(*names: str) -> tuple[str, ...]:
    out = []
    for name in names:
        value = os.environ.get(name)
        if value:
            out.append(value)
    return tuple(out)


def targets() -> list[Target]:
    """The complete allow-list. Anything not here cannot be cleaned."""
    home = Path.home()
    local = os.environ.get("LOCALAPPDATA", str(home / "AppData" / "Local"))
    temp = os.environ.get("TEMP") or os.environ.get("TMP") or ""
    return [
        Target("user_temp", "User temporary files", "dir",
               tuple(filter(None, [temp])),
               "Files applications left in %TEMP%. Safe to remove when idle."),
        Target("windows_temp", "Windows temporary files", "dir",
               tuple(filter(None, [str(Path(os.environ.get("WINDIR", r"C:\Windows"))
                                       / "Temp")])),
               "System-wide temp folder. Open documents there may be in use.",
               "Some files require administrator rights and will be skipped."),
        Target("thumbnails", "Thumbnail cache", "dir",
               tuple(filter(None, [str(Path(local) / "Microsoft" / "Windows"
                                       / "Explorer")])),
               "Rebuilt automatically the next time you browse folders."),
        Target("crash_dumps", "Crash dumps", "dir",
               tuple(filter(None, [str(Path(local) / "CrashDumps")])),
               "Memory dumps from crashed apps. Useful only for debugging."),
        Target("pip_cache", "Python package cache", "dir",
               tuple(filter(None, [str(Path(local) / "pip" / "cache")])),
               "Re-downloaded on demand. Safe to remove."),
        Target("recycle_bin", "Recycle Bin", "recycle", (),
               "Files you already deleted. Emptying this cannot be undone.",
               "This is the only team where recovery is impossible."),
    ]


def target_map() -> dict[str, Target]:
    return {t.key: t for t in targets()}


@dataclass
class Item:
    path: str
    size_bytes: int
    mtime: float


@dataclass
class Preview:
    target: str
    label: str
    items: list[Item] = field(default_factory=list)
    skipped: int = 0
    errors: int = 0
    caution: str = ""

    @property
    def bytes(self) -> int:
        return sum(i.size_bytes for i in self.items)

    def to_dict(self) -> dict[str, Any]:
        return {"key": self.target, "label": self.label, "files": len(self.items),
                "bytes": self.bytes, "size_human": human_bytes(self.bytes),
                "caution": self.caution, "skipped_recent": self.skipped,
                "errors": self.errors,
                "items": [{"path": i.path, "size_bytes": i.size_bytes,
                           "size_human": human_bytes(i.size_bytes)} for i in self.items[:500]]}


def _collect_dir(path: Path, cutoff: float) -> tuple[list[Item], int, int]:
    items: list[Item] = []
    skipped = 0
    errors = 0
    if not path.exists() or not path.is_dir():
        return items, skipped, errors
    for dirpath, _dirnames, filenames in os.walk(path, onerror=lambda _e: None):
        if len(items) >= _MAX_ITEMS_PER_TARGET:
            break
        for name in filenames:
            full = Path(dirpath) / name
            if is_protected(full):
                errors += 1
                continue
            try:
                st = full.stat()
            except OSError:
                errors += 1
                continue
            if st.st_mtime > cutoff:
                skipped += 1
                continue
            items.append(Item(str(full), st.st_size, st.st_mtime))
    return items, skipped, errors


def preview(keys: Optional[list[str]] = None) -> dict[str, Any]:
    """Measure every (or the chosen) cleanup target. Read-only."""
    chosen = target_map()
    use = [chosen[k] for k in (keys or list(chosen)) if k in chosen]
    cutoff = time.time() - MIN_AGE_MINUTES * 60
    previews: list[Preview] = []
    for target in use:
        if target.kind == "recycle":
            items, size, count = _recycle_info()
            previews.append(Preview(target.key, target.label, items=items,
                                    caution=target.caution))
            previews[-1].errors = 0
            continue
        merged: list[Item] = []
        skipped = errors = 0
        for raw in target.paths:
            collected, s, e = _collect_dir(Path(raw), cutoff)
            merged.extend(collected)
            skipped += s
            errors += e
        previews.append(Preview(target.key, target.label, items=merged,
                                skipped=skipped, errors=errors,
                                caution=target.caution))
    total = sum(p.bytes for p in previews)
    return {"ok": True, "targets": [p.to_dict() for p in previews],
            "total_bytes": total, "total_human": human_bytes(total),
            "min_age_minutes": MIN_AGE_MINUTES}


def _recycle_info() -> tuple[list[Item], int, int]:
    """Approximate size of the recycle bin via shutil-free shell queries.

    Windows does not expose a cheap size API. `SHQueryRecycleBin` through
    ctypes is exact and does not spawn a process, so it is used when available;
    otherwise the entry is reported with zero items and a note, never a guess.
    """
    try:
        import ctypes
        from ctypes import wintypes

        class SHQUERYRBINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD),
                        ("i64Size", ctypes.c_longlong),
                        ("i64NumItems", ctypes.c_longlong)]

        info = SHQUERYRBINFO()
        info.cbSize = ctypes.sizeof(SHQUERYRBINFO)
        hr = ctypes.windll.shell32.SHQueryRecycleBinW(None, ctypes.byref(info))
        if hr == 0 and info.i64Size >= 0:
            return ([Item("<Recycle Bin>", int(info.i64Size), 0.0)]
                    if info.i64Size else []), 0, 0
    except Exception:
        pass
    return [], 0, 0


def _send_to_recycle(paths: list[str]) -> tuple[int, int, str]:
    """Delete via the Recycle Bin when possible; report honestly when not."""
    removed = failed = 0
    note = ""
    try:
        from send2trash import send2trash
    except Exception:
        send2trash = None
        note = "send2trash is not installed; deletions were permanent"
    for raw in paths:
        try:
            if is_protected(raw):
                failed += 1
                continue
            if not Path(raw).exists():
                continue
            if send2trash is not None:
                send2trash(raw)
            else:
                Path(raw).unlink()
            removed += 1
        except Exception:
            failed += 1
    return removed, failed, note


def run(args: dict[str, Any], *, token: str = "") -> dict[str, Any]:
    """Delete the approved files of one target. Level 2: token required.

    The token must have been minted for the SAME target and file count that is
    being deleted — the interface mints it from the preview the user saw.
    """
    key = str(args.get("target") or "")
    chosen = target_map()
    if key not in chosen:
        return {"ok": False, "error": f"unknown cleanup target {key!r}"}
    target = chosen[key]
    paths = [str(p) for p in (args.get("paths") or [])]
    if not paths and target.kind == "dir":
        return {"ok": False, "error": "no files approved for deletion"}
    approved = {"paths": paths, "target": key}
    gate = default_guard().check("cleanup_run", approved, token=token)
    if not gate.allowed:
        return {"ok": False, "error": gate.reason,
                "needs_approval": gate.needs_approval}

    if target.kind == "recycle":
        removed, failed, note = _empty_recycle_bin()
        return {"ok": True, "target": key, "removed": removed, "failed": failed,
                "note": note or "Recycle Bin emptied.",
                "text": f"Recycle Bin emptied ({removed} item(s))."}

    # Re-validate every path now: the world may have changed since preview.
    safe: list[str] = []
    refused = 0
    cutoff = time.time() - MIN_AGE_MINUTES * 60
    for raw in paths:
        try:
            p = Path(raw).expanduser().resolve()
        except Exception:
            refused += 1
            continue
        if is_protected(p) or not _inside_targets(p, target) or not p.exists():
            refused += 1
            continue
        try:
            if p.stat().st_mtime > cutoff:
                refused += 1
                continue
        except OSError:
            refused += 1
            continue
        safe.append(str(p))

    reclaimed = 0
    for raw in safe:
        try:
            reclaimed += Path(raw).stat().st_size
        except OSError:
            pass
    removed, failed, note = _send_to_recycle(safe)
    return {"ok": True, "target": key, "removed": removed, "failed": failed + refused,
            "reclaimed_bytes": reclaimed, "reclaimed_human": human_bytes(reclaimed),
            "note": note,
            "text": f"Removed {removed} file(s), reclaimed {human_bytes(reclaimed)}"
                    + (f". {failed + refused} refused for safety." if failed + refused else ".")
                    + (f" {note}." if note else "")}


def _inside_targets(path: Path, target: Target) -> bool:
    for raw in target.paths:
        try:
            path.relative_to(Path(raw).expanduser().resolve())
            return True
        except (ValueError, OSError):
            continue
    return False


def _empty_recycle_bin() -> tuple[int, int, str]:
    try:
        import ctypes
        from ctypes import wintypes

        class SHQUERYRBINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD),
                        ("i64Size", ctypes.c_longlong),
                        ("i64NumItems", ctypes.c_longlong)]

        info = SHQUERYRBINFO()
        info.cbSize = ctypes.sizeof(SHQUERYRBINFO)
        ctypes.windll.shell32.SHQueryRecycleBinW(None, ctypes.byref(info))
        count = int(info.i64NumItems or 0)
        flags = 0x1 | 0x2 | 0x4          # NOCONFIRMATION | NOPROGRESS | NOSOUND
        ok = ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, flags) == 0
        return (count if ok else 0), (0 if ok else count), \
               ("" if ok else "Windows refused to empty the Recycle Bin")
    except Exception as exc:
        return 0, 0, f"Recycle Bin query failed: {exc}"


def summary_text(result: dict[str, Any]) -> str:
    if not result.get("ok"):
        return f"Cleanup failed: {result.get('error')}"
    lines = []
    for t in result["targets"]:
        if t["files"]:
            lines.append(f"{t['label']}: {t['size_human']} ({t['files']} files)")
    if not lines:
        return "Nothing worth cleaning was found."
    return ("Reclaimable: " + "; ".join(lines) +
            f". Total {result['total_human']}. Review the list, then approve the cleanup.")
