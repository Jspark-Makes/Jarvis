from __future__ import annotations

import os
import re
import sys
import threading
from pathlib import Path

_CACHE: list[dict[str, str]] = []
_CACHE_LOCK = threading.Lock()
_COMMAND_HANDLER = None


def discover_shortcuts() -> list[dict[str, str]]:
    """Return real Windows Start Menu shortcuts; never infer executable paths."""
    roots: list[Path] = []
    if sys.platform == "win32":
        appdata = Path(os.environ.get("APPDATA", ""))
        programdata = Path(os.environ.get("PROGRAMDATA", ""))
        roots.extend((appdata / "Microsoft/Windows/Start Menu/Programs",
                      programdata / "Microsoft/Windows/Start Menu/Programs"))
    entries: dict[str, dict[str, str]] = {}
    for root in roots:
        if not root.is_dir():
            continue
        try:
            for path in root.rglob("*"):
                if path.is_file() and path.suffix.lower() in {".lnk", ".url"}:
                    title = path.stem.strip()
                    if title and title.casefold() not in entries:
                        entries[title.casefold()] = {
                            "name": title, "path": str(path), "kind": "shortcut"
                        }
        except OSError:
            continue
    if sys.platform == "win32":
        try:
            import winreg
            registry_roots = (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE)
            access_views = (getattr(winreg, "KEY_WOW64_64KEY", 0),
                            getattr(winreg, "KEY_WOW64_32KEY", 0))
            for hive in registry_roots:
                for view in access_views:
                    try:
                        with winreg.OpenKey(hive,
                            r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths",
                            0, winreg.KEY_READ | view) as root:
                            index = 0
                            while True:
                                try:
                                    app_key = winreg.EnumKey(root, index)
                                except OSError:
                                    break
                                index += 1
                                try:
                                    with winreg.OpenKey(root, app_key) as entry:
                                        raw_path, _ = winreg.QueryValueEx(entry, None)
                                    executable = Path(str(raw_path).strip().strip('"'))
                                    if executable.is_file() and executable.suffix.lower() == ".exe":
                                        title = executable.stem.strip()
                                        if title and title.casefold() not in entries:
                                            entries[title.casefold()] = {
                                                "name": title, "path": str(executable),
                                                "kind": "registered"
                                            }
                                except (OSError, TypeError, ValueError):
                                    continue
                    except OSError:
                        continue
        except ImportError:
            pass
    result = sorted(entries.values(), key=lambda row: row["name"].casefold())
    with _CACHE_LOCK:
        _CACHE[:] = result
    return result


def cached_shortcuts() -> list[dict[str, str]]:
    with _CACHE_LOCK:
        return list(_CACHE)


def set_command_handler(handler) -> None:
    global _COMMAND_HANDLER
    with _CACHE_LOCK:
        _COMMAND_HANDLER = handler


def open_app_command(text: str) -> str | None:
    """Resolve only an unambiguous app name from the discovered shortcut cache."""
    match = re.fullmatch(r"(?:please\s+)?(?:open|launch|start)\s+(?:the\s+)?(.+?)(?:\s+on\s+vynex)?[.!]?", text.strip(), re.I)
    if not match:
        return None
    requested = re.sub(r"\s+", " ", match.group(1)).strip().casefold()
    requested = {"vs code": "visual studio code", "vscode": "visual studio code"}.get(
        requested, requested)
    apps = cached_shortcuts()
    exact = [row for row in apps if row["name"].casefold() == requested]
    candidates = exact or [row for row in apps
                           if requested in row["name"].casefold()
                           or row["name"].casefold() in requested]
    if len(candidates) != 1:
        return None
    try:
        name = launch_shortcut(candidates[0]["path"])
    except Exception as exc:
        return f"Could not open {candidates[0]['name']}: {exc}"
    return f"Opened {name}."


def open_folder_command(text: str, *, home: Path | None = None) -> str | None:
    """Open a standard or Projects folder only when its real path exists."""
    match = re.fullmatch(
        r"(?:please\s+)?open\s+(?:my\s+)?(desktop|downloads|documents|pictures|music|videos|projects)\s+folder[.!]?",
        text.strip(), re.I)
    if not match:
        return None
    root = home or Path.home()
    name = match.group(1).casefold()
    one_drive = Path(os.environ["OneDrive"]) if os.environ.get("OneDrive") else None
    candidates = {
        "desktop": [root / "Desktop"] + ([one_drive / "Desktop"] if one_drive else []),
        "downloads": [root / "Downloads"],
        "documents": [root / "Documents"] + ([one_drive / "Documents"] if one_drive else []),
        "pictures": [root / "Pictures"] + ([one_drive / "Pictures"] if one_drive else []),
        "music": [root / "Music"] + ([one_drive / "Music"] if one_drive else []),
        "videos": [root / "Videos"] + ([one_drive / "Videos"] if one_drive else []),
        "projects": [root / "Projects", root / "Documents" / "Projects"],
    }[name]
    existing = list(dict.fromkeys(path.resolve() for path in candidates if path.is_dir()))
    if len(existing) != 1:
        return None
    path = existing[0]
    try:
        if sys.platform == "win32":
            os.startfile(str(path))  # type: ignore[attr-defined]
        else:
            import subprocess
            opener = "open" if sys.platform == "darwin" else "xdg-open"
            subprocess.Popen([opener, str(path)], close_fds=True)
    except Exception as exc:
        return f"Could not open {name} folder: {exc}"
    return f"Opened {name} folder."


def route_launcher_command(text: str) -> str | None:
    """Handle simple launcher requests locally; unknown requests fall through."""
    raw = text.strip()
    if raw.casefold() in {"show my favorite applications", "show my favourite applications",
                          "show favorite applications", "show favourites", "show favorites"}:
        with _CACHE_LOCK:
            handler = _COMMAND_HANDLER
        if handler:
            handler("favorites")
            return "Opening your application favorites."
        return None
    match = re.fullmatch(
        r"(?:convert|change)\s+.+?\s+to\s+(png|jpg|jpeg|webp|bmp|pdf|docx|odt|rtf|txt|html|mp3|wav|mp4|webm|mkv)[.!]?",
        raw, re.I)
    if match:
        with _CACHE_LOCK:
            handler = _COMMAND_HANDLER
        if handler:
            handler("convert:" + match.group(1).lower())
            return f"Choose the files to convert to {match.group(1).upper()}."
    folder_result = open_folder_command(raw)
    if folder_result is not None:
        return folder_result
    return open_app_command(raw)


def launch_shortcut(path: str) -> str:
    """Launch an exact, user-selected shortcut path through Windows Shell."""
    target = Path(path).expanduser()
    if not target.is_file() or target.suffix.lower() not in {".lnk", ".url", ".exe"}:
        raise ValueError("Choose an existing application shortcut or executable.")
    if sys.platform == "win32":
        os.startfile(str(target))  # type: ignore[attr-defined]
    else:
        import subprocess
        subprocess.Popen([str(target)], close_fds=True)
    return target.stem
