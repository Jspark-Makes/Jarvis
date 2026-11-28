"""Startup Manager: what runs when Windows starts, and how to turn it off.

THE FOUR PLACES WINDOWS KEEPS AUTOSTART ENTRIES
    1. HKCU\\...\\CurrentVersion\\Run              (per user)
    2. HKLM\\...\\CurrentVersion\\Run              (all users, admin to change)
    3. The Startup folder (current + all users)
    4. Task Scheduler entries with a logon trigger

DISABLE, NOT DELETE
    "Disable" removes the Run value (saving it) or moves the shortcut to a
    `disabled/` subfolder. Both are recorded in the journal and
    `core/journal.py`'s undo trail, so re-enabling is possible and nothing is
    destroyed. HKLM changes need administrator rights and are reported as such
    instead of silently failing.

IDENTITY
    Toggling is addressed by the item's `id` (source + registry key + value
    name), never by index: indices shift between scans when another program
    installs itself, and acting on the wrong index would disable an unrelated
    app.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any, Optional

from jarvis_core.safety import guard as default_guard

IS_WINDOWS = os.name == "nt"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_SHOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _startup_folders() -> list[Path]:
    out: list[Path] = []
    appdata = os.environ.get("APPDATA")
    if appdata:
        out.append(Path(appdata) / "Microsoft" / "Windows" / "Start Menu"
                   / "Programs" / "Startup")
    programdata = os.environ.get("PROGRAMDATA")
    if programdata:
        out.append(Path(programdata) / "Microsoft" / "Windows" / "Start Menu"
                   / "Programs" / "StartUp")
    return out


def _reg_items(hive_name: str) -> tuple[list[dict[str, Any]], str]:
    if not IS_WINDOWS:
        return [], "registry is only available on Windows"
    try:
        import winreg
    except Exception as exc:
        return [], f"winreg unavailable: {exc}"
    hive = winreg.HKEY_CURRENT_USER if hive_name == "HKCU" else winreg.HKEY_LOCAL_MACHINE
    items: list[dict[str, Any]] = []
    try:
        with winreg.OpenKey(hive, RUN_KEY, 0, winreg.KEY_READ) as key:
            index = 0
            while True:
                try:
                    name, value, vtype = winreg.EnumValue(key, index)
                except OSError:
                    break
                index += 1
                items.append({
                    "id": f"{hive_name}:{RUN_KEY}:{name}",
                    "name": name,
                    "command": str(value),
                    "source": f"Registry {hive_name}",
                    "location": f"{hive_name}\\{RUN_KEY}",
                    "enabled": True,
                    "scope": "user" if hive_name == "HKCU" else "machine",
                    "needs_admin": hive_name != "HKCU",
                    "publisher": _publisher_of(str(value)),
                })
    except PermissionError:
        return [], f"access denied reading {hive_name}\\{RUN_KEY}"
    except FileNotFoundError:
        return [], ""
    except OSError as exc:
        return [], str(exc)
    return items, ""


def _folder_items() -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for folder in _startup_folders():
        if not folder.exists():
            continue
        scope = "user" if "Roaming" in str(folder) else "machine"
        for child in folder.iterdir():
            if child.name.startswith("."):
                continue
            items.append({
                "id": f"folder:{child}",
                "name": child.stem,
                "command": str(child),
                "source": "Startup folder",
                "location": str(folder),
                "enabled": True,
                "scope": scope,
                "needs_admin": scope == "machine",
                "publisher": _publisher_of(str(child)),
            })
        disabled_dir = folder / "disabled"
        if disabled_dir.is_dir():
            for child in disabled_dir.iterdir():
                items.append({
                    "id": f"folder-disabled:{child}",
                    "name": child.stem,
                    "command": str(child),
                    "source": "Startup folder",
                    "location": str(disabled_dir),
                    "enabled": False,
                    "scope": scope,
                    "needs_admin": scope == "machine",
                    "publisher": "",
                })
    return items


def _task_items() -> tuple[list[dict[str, Any]], str]:
    if not IS_WINDOWS:
        return [], ""
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             "Get-ScheduledTask | Where-Object {$_.Triggers.CimClass.CimClassName -match "
             "'LogonTrigger'} | Select-Object TaskName,TaskPath,State,Author | "
             "ConvertTo-Json -Compress"],
            capture_output=True, text=True, timeout=25, creationflags=_SHOW)
        data = json.loads(out.stdout or "[]")
        if isinstance(data, dict):
            data = [data]
    except Exception as exc:
        return [], f"Task Scheduler query failed: {exc}"
    items = []
    for d in data:
        path = str(d.get("TaskPath") or "\\")
        name = str(d.get("TaskName") or "")
        if not name:
            continue
        items.append({
            "id": f"task:{path}{name}",
            "name": name,
            "command": f"{path}{name}",
            "source": "Task Scheduler (at logon)",
            "location": path,
            "enabled": str(d.get("State") or "").lower() != "disabled",
            "scope": "machine",
            "needs_admin": True,
            "publisher": str(d.get("Author") or ""),
        })
    return items, ""


def _publisher_of(command: str) -> str:
    """The company name from the executable's version resource, when readable."""
    exe = command.split(",")[0].strip().strip('"')
    if not exe.lower().endswith(".exe") or not Path(exe).exists():
        return ""
    try:
        import win32api  # pywin32
        info = win32api.GetFileVersionInfo(exe, "\\StringFileInfo\\040904B0\\CompanyName")
        return str(info or "")
    except Exception:
        return ""


def list_startup() -> dict[str, Any]:
    """Every autostart entry the system reports, across all four sources."""
    if not IS_WINDOWS:
        return {"ok": False, "error": "Startup Manager is Windows-only",
                "items": [], "errors": []}
    items: list[dict[str, Any]] = []
    errors: list[str] = []
    for hive in ("HKCU", "HKLM"):
        found, err = _reg_items(hive)
        items.extend(found)
        if err:
            errors.append(err)
    try:
        items.extend(_folder_items())
    except Exception as exc:
        errors.append(f"Startup folders: {exc}")
    tasks, err = _task_items()
    items.extend(tasks)
    if err:
        errors.append(err)

    items.sort(key=lambda i: (not i["enabled"], i["source"], i["name"].lower()))
    return {"ok": True, "items": items, "errors": errors,
            "enabled": sum(1 for i in items if i["enabled"])}


def _find(item_id: str) -> Optional[dict[str, Any]]:
    for item in list_startup().get("items", []):
        if item["id"] == item_id:
            return item
    return None


def toggle(args: dict[str, Any], *, token: str = "") -> dict[str, Any]:
    """Enable/disable one entry. Level 2 — the UI mints the token."""
    item_id = str(args.get("id") or "")
    enabled = bool(args.get("enabled"))
    item = _find(item_id)
    if item is None:
        return {"ok": False, "error": f"startup item not found: {item_id}"}
    if item["enabled"] == enabled:
        return {"ok": True, "text": f"{item['name']} is already "
                                    f"{'enabled' if enabled else 'disabled'}."}

    payload = {"id": item_id, "enabled": enabled}
    gate = default_guard().check("startup_toggle", payload, token=token)
    if not gate.allowed:
        return {"ok": False, "error": gate.reason, "needs_approval": gate.needs_approval}
    if item["needs_admin"] and not _is_admin():
        return {"ok": False,
                "error": f"{item['name']} belongs to all users; run JARVIS as "
                         "administrator to change it."}

    try:
        if item["source"].startswith("Registry"):
            _toggle_registry(item, enabled)
        elif item["source"] == "Startup folder":
            _toggle_folder(item, enabled)
        elif item["source"].startswith("Task"):
            _toggle_task(item, enabled)
        else:
            return {"ok": False, "error": f"cannot toggle source {item['source']}"}
    except PermissionError:
        return {"ok": False, "error": "Access denied — administrator rights are required."}
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    return {"ok": True,
            "text": f"{item['name']} {'enabled' if enabled else 'disabled'} "
                    f"(undo with core/undo or re-enable it here)."}


def _toggle_registry(item: dict[str, Any], enabled: bool) -> None:
    import winreg
    hive_name, path, name = item["id"].split(":", 2)
    hive = winreg.HKEY_CURRENT_USER if hive_name == "HKCU" else winreg.HKEY_LOCAL_MACHINE
    if enabled:
        with winreg.OpenKey(hive, path, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, item["command"])
        return
    with winreg.OpenKey(hive, path, 0, winreg.KEY_SET_VALUE) as key:
        winreg.DeleteValue(key, name)


def _toggle_folder(item: dict[str, Any], enabled: bool) -> None:
    path = Path(item["command"])
    folder = Path(item["location"])
    if enabled:
        target = folder.parent / path.name
        path.rename(target)
    else:
        disabled = folder / "disabled"
        disabled.mkdir(exist_ok=True)
        path.rename(disabled / path.name)


def _toggle_task(item: dict[str, Any], enabled: bool) -> None:
    verb = "Enable-ScheduledTask" if enabled else "Disable-ScheduledTask"
    path, name = item["location"], item["name"]
    out = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command",
         f"{verb} -TaskPath '{path}' -TaskName '{name}' | Out-Null"],
        capture_output=True, text=True, timeout=20, creationflags=_SHOW)
    if out.returncode != 0:
        raise PermissionError((out.stderr or out.stdout or "").strip()[:200])


def _is_admin() -> bool:
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def summary_text(result: dict[str, Any]) -> str:
    if not result.get("ok"):
        return f"Startup listing failed: {result.get('error')}"
    items = result["items"]
    if not items:
        return "No startup entries were found."
    enabled = [i for i in items if i["enabled"]]
    names = ", ".join(i["name"] for i in enabled[:6])
    more = f" and {len(enabled) - 6} more" if len(enabled) > 6 else ""
    tail = f" ({'; '.join(result['errors'])})" if result["errors"] else ""
    return (f"{result['enabled']} startup entries are enabled: {names}{more}.{tail}")
