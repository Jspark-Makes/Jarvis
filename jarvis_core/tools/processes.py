"""Process list control.

STOPPING A PROCESS IS LEVEL 2
    It terminates whatever the user is doing. `stop()` therefore requires a
    UI-minted token bound to (pid, name), and refuses a small set of processes
    that stop the desktop or the security stack if killed. The refusal is
    mechanical, not moral: killing `winlogon` does not "clean up", it logs the
    user out of a session with unsaved work.
"""

from __future__ import annotations

import os
from typing import Any

from jarvis_core.safety import guard as default_guard

# Killing any of these either ends the session or disables security.
_NEVER_STOP = frozenset({
    "system", "registry", "smss.exe", "csrss.exe", "wininit.exe", "winlogon.exe",
    "services.exe", "lsass.exe", "svchost.exe", "dwm.exe", "explorer.exe",
    "msmpeng.exe", "securityhealthservice.exe", "nissrv.exe", "msmpsvc.exe",
})


def _psutil():
    import psutil
    return psutil


def list_processes(limit: int = 200, sort: str = "memory") -> dict[str, Any]:
    """Processes with CPU and memory, highest first."""
    try:
        psutil = _psutil()
    except Exception as exc:
        return {"ok": False, "error": f"psutil is not installed ({exc})", "processes": []}
    rows = []
    for proc in psutil.process_iter(["pid", "name", "username", "memory_info",
                                     "cpu_percent", "create_time"]):
        try:
            info = proc.info
            mem = info["memory_info"].rss if info["memory_info"] else 0
            rows.append({
                "pid": info["pid"],
                "name": info["name"] or "?",
                "user": (info["username"] or "").split("\\")[-1],
                "mem_bytes": int(mem),
                "cpu_percent": round(float(info["cpu_percent"] or 0.0), 1),
                "started": info["create_time"] or 0,
                "protected": (info["name"] or "").casefold() in _NEVER_STOP,
            })
        except Exception:
            continue
    key = (lambda p: p["cpu_percent"]) if sort == "cpu" else (lambda p: p["mem_bytes"])
    rows.sort(key=key, reverse=True)
    return {"ok": True, "processes": rows[:max(1, int(limit))], "total": len(rows)}


def find(name_or_pid: str) -> dict[str, Any]:
    """Locate one process by pid or (case-insensitive) name fragment."""
    try:
        psutil = _psutil()
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    wanted = str(name_or_pid).strip()
    matches = []
    for proc in psutil.process_iter(["pid", "name", "memory_info"]):
        try:
            info = proc.info
            if (wanted.isdigit() and int(wanted) == info["pid"]) or \
                    wanted.casefold() in (info["name"] or "").casefold():
                matches.append({"pid": info["pid"], "name": info["name"],
                                "mem_bytes": int(info["memory_info"].rss
                                                 if info["memory_info"] else 0)})
        except Exception:
            continue
    return {"ok": True, "matches": matches}


def stop(args: dict[str, Any], *, token: str = "") -> dict[str, Any]:
    """Terminate a process after a Level-2 approval. Refuses protected names."""
    pid = args.get("pid")
    name = str(args.get("name") or "")
    if pid is None and name:
        found = find(name)
        matches = found.get("matches") or []
        if not matches:
            return {"ok": False, "error": f"no process matches {name!r}"}
        pid, name = matches[0]["pid"], matches[0]["name"]
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return {"ok": False, "error": "a pid or name is required"}

    try:
        psutil = _psutil()
        proc = psutil.Process(pid)
        real_name = proc.name()
    except Exception as exc:
        return {"ok": False, "error": f"process {pid} not found: {exc}"}

    if real_name.casefold() in _NEVER_STOP:
        return {"ok": False,
                "error": f"{real_name} is protected — stopping it would end your "
                         "session or disable security."}
    if pid == os.getpid():
        return {"ok": False, "error": "refusing to stop JARVIS itself from here"}

    payload = {"pid": pid, "name": real_name}
    gate = default_guard().check("process_stop", payload, token=token)
    if not gate.allowed:
        return {"ok": False, "error": gate.reason, "needs_approval": gate.needs_approval}

    try:
        proc.terminate()
        proc.wait(timeout=5)
        return {"ok": True, "text": f"Stopped {real_name} (pid {pid})."}
    except psutil.TimeoutExpired:
        try:
            proc.kill()
            return {"ok": True, "text": f"{real_name} did not exit; force-killed it."}
        except Exception as exc:
            return {"ok": False, "error": f"could not stop {real_name}: {exc}"}
    except Exception as exc:
        return {"ok": False, "error": f"could not stop {real_name}: {exc}"}


def open_app(args: dict[str, Any], *, token: str = "") -> dict[str, Any]:
    """Launch a program or document with the OS default handler. Level 2."""
    target = str(args.get("target") or "").strip()
    if not target:
        return {"ok": False, "error": "nothing to open"}
    gate = default_guard().check("app_launch", {"target": target}, token=token)
    if not gate.allowed:
        return {"ok": False, "error": gate.reason, "needs_approval": gate.needs_approval}
    try:
        if os.name == "nt":
            os.startfile(target)                              # noqa: S606
        else:
            import subprocess
            subprocess.Popen([target])
        return {"ok": True, "text": f"Opened {target}."}
    except Exception as exc:
        return {"ok": False, "error": f"cannot open {target}: {exc}"}
