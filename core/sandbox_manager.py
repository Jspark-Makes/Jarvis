"""Conservative project workspace manager and optional Docker runner.

Restricted mode only manages disposable workspace files. It does not execute
commands and is explicitly not a security boundary. Docker execution is enabled
only when a local Docker daemon and a locally cached image are available.
"""
from __future__ import annotations

import json
import hashlib
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from core.paths import data_path

ROOT = data_path("sandboxes")
EXPORT_ROOT = Path.home() / "Documents" / "JARVIS Exports"
_lock = threading.RLock()
_running: dict[str, subprocess.Popen] = {}
_MAX_OUTPUT = 20000
_MAX_SECONDS = 1800
_MAX_TASKS = 1
_MAX_IMPORT_BYTES = 200 * 1024 * 1024
_MAX_IMPORT_FILES = 2000
_SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", "profiles", "browser data", "browser profiles", "user data", "appdata", ".ssh", ".aws", ".azure", ".gnupg", "chrome", "edge", "firefox", "mozilla"}
_SECRET_FILES = {".env", "credentials.json", "api_keys.json", "secrets.json"}


def _docker() -> str | None:
    return shutil.which("docker")


def _docker_status() -> tuple[bool, str, list[str]]:
    exe = _docker()
    if not exe:
        return False, "Docker is not installed.", []
    try:
        result = subprocess.run([exe, "info", "--format", "{{.ServerVersion}}"],
                                capture_output=True, text=True, timeout=4,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if result.returncode:
            return False, "Docker is installed, but its local engine is not running.", []
        images = subprocess.run([exe, "image", "ls", "--format", "{{.Repository}}:{{.Tag}}"],
                                capture_output=True, text=True, timeout=5,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        available = [line.strip() for line in images.stdout.splitlines()
                     if line.strip() and not line.strip().endswith(":<none>")]
        return True, "Docker engine is ready. Only cached images are used; no image is downloaded automatically.", available
    except (OSError, subprocess.TimeoutExpired):
        return False, "Could not verify the local Docker engine.", []


def _safe_dir(task_id: str) -> Path | None:
    if not re.fullmatch(r"task-[a-f0-9]{12}", str(task_id)):
        return None
    root = ROOT.resolve()
    candidate = (root / task_id).resolve()
    if candidate.parent != root:
        return None
    return candidate


def _manifest(path: Path) -> dict[str, Any]:
    try:
        value = json.loads((path / "task.json").read_text("utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def list_workspaces() -> list[dict[str, Any]]:
    ROOT.mkdir(parents=True, exist_ok=True)
    rows = []
    for path in ROOT.iterdir():
        if not path.is_dir() or not _safe_dir(path.name):
            continue
        meta = _manifest(path)
        rows.append({"id": path.name, "created": meta.get("created"),
                     "label": str(meta.get("label") or "Sandbox task")[:100],
                     "files": sum(1 for child in path.rglob("*") if child.is_file()),
                     "history": meta.get("history", [])[-10:] if isinstance(meta.get("history"), list) else []})
    return sorted(rows, key=lambda row: row.get("created") or "", reverse=True)


def status() -> dict[str, Any]:
    ready, detail, images = _docker_status()
    resources = []
    docker = _docker()
    if ready and docker:
        with _lock:
            active = list(_running)
        for task_id in active:
            try:
                found = subprocess.run([docker, "ps", "-q", "--filter", f"label=jarvis.task={task_id}"],
                                       capture_output=True, text=True, timeout=3,
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                container_id = next(iter(found.stdout.splitlines()), "").strip()
                if not container_id:
                    continue
                stats = subprocess.run([docker, "stats", "--no-stream", "--format", "{{.CPUPerc}}|{{.MemUsage}}", container_id],
                                       capture_output=True, text=True, timeout=3,
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                top = subprocess.run([docker, "top", container_id], capture_output=True,
                                     text=True, timeout=3,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                fields = (stats.stdout.strip().split("|", 1) + [""])[:2]
                resources.append({"task": task_id, "cpu": fields[0], "memory": fields[1],
                                  "processes": max(0, len(top.stdout.splitlines()) - 1) if top.returncode == 0 else None})
            except (OSError, subprocess.TimeoutExpired):
                continue
    return {"ok": True, "backend": "docker" if ready else "restricted",
            "isolated": bool(ready), "execution_enabled": bool(ready),
            "detail": detail if ready else detail + " Restricted mode can manage temporary files but cannot safely run generated code.",
            "available_images": images, "running": list(_running), "resources": resources,
            "max_concurrent": _MAX_TASKS, "workspaces": list_workspaces()}


def create(label: str = "Sandbox task") -> dict[str, Any]:
    ROOT.mkdir(parents=True, exist_ok=True)
    task_id = "task-" + uuid.uuid4().hex[:12]
    path = ROOT / task_id
    path.mkdir(mode=0o700)
    (path / "task.json").write_text(json.dumps({
        "id": task_id, "label": str(label).strip()[:100] or "Sandbox task",
        "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "history": [],
    }, indent=2), "utf-8")
    return {"ok": True, "workspace": task_id}


def import_folder(task_id: str, source: str, confirmed: bool = False) -> dict[str, Any]:
    if not confirmed:
        return {"ok": False, "error": "Confirm access to this host folder before copying files."}
    workspace = _safe_dir(task_id)
    root = Path(source).expanduser().resolve()
    if not workspace or not workspace.is_dir() or not root.is_dir():
        return {"ok": False, "error": "Choose an existing folder and workspace."}
    if root == Path(root.anchor) or root == Path.home().resolve():
        return {"ok": False, "error": "Choose a project subfolder, not the drive or entire personal folder."}
    dest = workspace / "project"
    if dest.exists():
        return {"ok": False, "error": "This workspace already contains copied project files. Reset it first."}
    files: list[tuple[Path, Path]] = []
    total = 0
    try:
        for base, dirs, names in os.walk(root, followlinks=False):
            dirs[:] = [d for d in dirs if d.casefold() not in _SKIP_DIRS and not (Path(base) / d).is_symlink()]
            rel = Path(base).relative_to(root)
            for name in names:
                src = Path(base) / name
                folded = name.casefold()
                if (src.is_symlink() or folded in _SECRET_FILES or folded.startswith(".env")
                        or folded.startswith("api_keys.") or folded.endswith((".pem", ".key"))):
                    continue
                size = src.stat().st_size
                total += size
                if len(files) >= _MAX_IMPORT_FILES or total > _MAX_IMPORT_BYTES:
                    return {"ok": False, "error": "Project copy is over the safety limit (2000 files or 200 MB). Choose a smaller folder."}
                files.append((src, rel / name))
        dest.mkdir()
        for src, rel in files:
            target = dest / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, target)
    except OSError as exc:
        shutil.rmtree(dest, ignore_errors=True)
        return {"ok": False, "error": f"Could not safely copy project files: {exc}"}
    return {"ok": True, "files": len(files), "bytes": total}


def workspace_files(task_id: str) -> dict[str, Any]:
    workspace = _safe_dir(task_id)
    if not workspace or not workspace.is_dir():
        return {"ok": False, "error": "Workspace was not found."}
    rows = []
    for item in workspace.rglob("*"):
        if not item.is_file() or item.is_symlink() or item.name == "task.json":
            continue
        try:
            rows.append({"path": item.relative_to(workspace).as_posix(), "bytes": item.stat().st_size})
        except OSError:
            continue
    return {"ok": True, "files": rows[:5000]}


def export_files(task_id: str, relative_paths: list[str], confirmed: bool = False) -> dict[str, Any]:
    if not confirmed:
        return {"ok": False, "error": "Confirm export before writing files to your Documents folder."}
    workspace = _safe_dir(task_id)
    if not workspace or not workspace.is_dir() or not isinstance(relative_paths, list) or not relative_paths:
        return {"ok": False, "error": "Choose a workspace and at least one file."}
    export_root = EXPORT_ROOT / task_id
    exported = []
    try:
        for raw in relative_paths[:100]:
            if not isinstance(raw, str) or len(raw) > 500:
                continue
            lexical = workspace / raw
            source = lexical.resolve()
            if (lexical.name == "task.json" or lexical.is_symlink()
                    or workspace.resolve() not in source.parents or not source.is_file()):
                continue
            target = (export_root / source.relative_to(workspace)).resolve()
            if export_root.resolve() not in target.parents:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
            exported.append(str(target))
    except OSError as exc:
        return {"ok": False, "error": f"Export could not be completed: {exc}", "exported": exported}
    return {"ok": True, "exported": exported, "folder": str(export_root)}


def run(task_id: str, image: str, argv: list[str], *, network_approved: bool = False,
        timeout: int = 300) -> dict[str, Any]:
    """Run an argument vector inside Docker; never invokes a host shell."""
    path = _safe_dir(task_id)
    if not path or not path.is_dir():
        return {"ok": False, "error": "Workspace was not found."}
    if not isinstance(argv, list) or not argv or len(argv) > 64 or any(
            not isinstance(arg, str) or len(arg) > 2000 or "\x00" in arg for arg in argv):
        return {"ok": False, "error": "Provide a valid command as a list of arguments."}
    ready, detail, images = _docker_status()
    if not ready:
        return {"ok": False, "error": "Code execution is disabled. " + detail + " Restricted mode is not an isolated runner."}
    if image not in images or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/:@-]{0,250}", image):
        return {"ok": False, "error": "Choose an image already present on this PC. JARVIS will not download images."}
    with _lock:
        if len(_running) >= _MAX_TASKS:
            return {"ok": False, "error": "Only one sandbox task can run at a time on this PC."}
        docker = _docker()
        if not docker:
            return {"ok": False, "error": "Docker became unavailable."}
        command = [docker, "run", "--rm", "--pull=never", "--label", f"jarvis.task={task_id}",
                   "--network=bridge" if network_approved else "--network=none",
                   "--memory=1536m", "--cpus=2", "--pids-limit=128", "--cap-drop=ALL",
                   "--security-opt=no-new-privileges", "--read-only", "--tmpfs=/tmp:rw,noexec,nosuid,size=128m",
                   "--mount", f"type=bind,source={path.resolve()},target=/work", "--workdir=/work",
                   "--entrypoint", argv[0], image, *argv[1:]]
        started = time.monotonic()
        try:
            proc = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, text=True,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError as exc:
            return {"ok": False, "error": f"Could not start Docker: {exc}"}
        _running[task_id] = proc
    try:
        out, err = proc.communicate(timeout=max(1, min(int(timeout), _MAX_SECONDS)))
    except subprocess.TimeoutExpired:
        proc.kill()
        out, err = proc.communicate()
        err = (err or "") + "\nTask stopped after reaching its time limit."
    finally:
        with _lock:
            _running.pop(task_id, None)
    elapsed = round(time.monotonic() - started, 2)
    result = {"ok": proc.returncode == 0, "code": proc.returncode, "seconds": elapsed,
              "stdout": (out or "")[:_MAX_OUTPUT], "stderr": (err or "")[:4000]}
    meta = _manifest(path)
    history = meta.get("history") if isinstance(meta.get("history"), list) else []
    digest = hashlib.sha256("\0".join(argv).encode("utf-8", "replace")).hexdigest()
    history.append({"time": time.time(), "program": argv[0], "command_sha256": digest,
                    "code": proc.returncode, "seconds": elapsed})
    meta["history"] = history[-100:]
    (path / "task.json").write_text(json.dumps(meta, indent=2), "utf-8")
    return result


def stop(task_id: str) -> dict[str, Any]:
    with _lock:
        proc = _running.get(task_id)
    if not proc:
        return {"ok": True, "stopped": False, "message": "No task is running."}
    docker = _docker()
    if docker:
        try:
            found = subprocess.run([docker, "ps", "-q", "--filter", f"label=jarvis.task={task_id}"],
                                   capture_output=True, text=True, timeout=3,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            for container_id in found.stdout.splitlines():
                subprocess.run([docker, "stop", "--time", "1", container_id.strip()],
                               capture_output=True, timeout=4,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.TimeoutExpired):
            pass
    proc.terminate()
    return {"ok": True, "stopped": True}


def reset(task_id: str) -> dict[str, Any]:
    path = _safe_dir(task_id)
    if not path or not path.is_dir():
        return {"ok": False, "error": "Workspace was not found."}
    if task_id in _running:
        return {"ok": False, "error": "Stop the running task before resetting its workspace."}
    for child in path.iterdir():
        if child.name == "task.json":
            continue
        if child.is_symlink() or child.is_file():
            child.unlink(missing_ok=True)
        elif child.is_dir():
            shutil.rmtree(child)
    return {"ok": True}


def delete(task_id: str, confirmed: bool = False) -> dict[str, Any]:
    if confirmed is not True:
        return {"ok": False, "error": "Confirm workspace deletion in the JARVIS interface."}
    path = _safe_dir(task_id)
    if not path or not path.is_dir():
        return {"ok": False, "error": "Workspace was not found."}
    if task_id in _running:
        return {"ok": False, "error": "Stop the running task before deleting its workspace."}
    shutil.rmtree(path)
    return {"ok": True}
