"""Professional JARVIS diagnostics and conservative repair tool.

Run:
    python -m core.diagnostics
    python -m core.diagnostics --json
    python -m core.diagnostics --fix

The fixer only performs deterministic housekeeping: it creates required local
folders and reports actionable dependency/config problems. It never edits source
code, deletes user data, or installs packages automatically.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import py_compile
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

from core.paths import RESOURCE_ROOT, USER_DATA_DIR

BASE_DIR = RESOURCE_ROOT


@dataclass
class Finding:
    check: str
    status: str
    message: str
    fix: str = ""


def _finding(check: str, status: str, message: str, fix: str = "") -> Finding:
    return Finding(check, status, message, fix)


def check_python() -> Finding:
    version = sys.version_info
    if version >= (3, 10):
        return _finding("python", "ok", f"Python {version.major}.{version.minor}.{version.micro}")
    return _finding("python", "error", "Python 3.10 or newer is required", "Install a supported Python version.")


def check_paths() -> list[Finding]:
    findings = []
    if getattr(sys, "frozen", False):
        for relative in ("config", "plugins", "jarvis/ui/nexus"):
            path = BASE_DIR / relative
            findings.append(_finding(
                f"path:{relative}", "ok" if path.is_dir() else "error",
                "Packaged resource exists" if path.is_dir() else "Packaged resource is missing"))
        findings.append(_finding(
            "path:user_data", "ok" if USER_DATA_DIR.is_dir() else "warning",
            "Writable user-data folder is available" if USER_DATA_DIR.is_dir()
            else "User-data folder will be created on first save"))
        return findings
    for relative in ("config", "logs", "memory", "web_ui", "plugins"):
        path = BASE_DIR / relative
        if path.is_dir():
            findings.append(_finding(f"path:{relative}", "ok", "Directory exists"))
        elif relative in {"logs", "memory"}:
            # These are runtime data folders and are intentionally absent from
            # clean Git checkouts; the app creates them when first needed.
            findings.append(_finding(f"path:{relative}", "warning",
                                     "Created automatically when first needed"))
        else:
            findings.append(_finding(f"path:{relative}", "error", "Directory is missing", f"Create {path}"))
    # ui.py was the old PyQt6 HUD. The NEXUS shell (jarvis/ui/nexus) replaced it
    # and main.py no longer imports it, so requiring it here reported a permanent
    # "File is missing" error on a perfectly healthy install.
    for relative in ("main.py", "jarvis/ui/nexus/window.py",
                     "jarvis/ui/nexus/index.html", "launch_jarvis.cmd"):
        path = BASE_DIR / relative
        status = "ok" if path.is_file() else "error"
        findings.append(_finding(f"file:{relative}", status, "File exists" if path.is_file() else "File is missing"))
    for relative in ("config", "logs", "memory", "web_ui", "plugins"):
        path = USER_DATA_DIR / relative
        findings.append(_finding(
            f"path:user:{relative}", "ok" if path.is_dir() else "warning",
            "User data directory exists" if path.is_dir()
            else "Created automatically when first needed"))
    return findings


def check_config() -> Finding:
    path = USER_DATA_DIR / "config" / "api_keys.json"
    data = {}
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception as error:
            return _finding("config", "error", f"Configuration is invalid JSON: {error}", "Back up and recreate config/api_keys.json.")
        if not isinstance(data, dict):
            return _finding("config", "error", "Configuration root must be a JSON object")
    # Ask core.secrets, not this file. Keys moved to .env in the NEXUS migration,
    # and reading only the JSON reported "Gemini API key is missing" on a machine
    # whose .env held a working key - a false alarm on every launch, which is the
    # quickest way to teach someone to ignore diagnostics.
    try:
        from core import secrets as secret_store
        key = secret_store.get("gemini_api_key")
        source = secret_store.audit().get("gemini_api_key", {}).get("source", "")
    except Exception:
        key = str(data.get("gemini_api_key") or "").strip()
        source = "config" if key else ""
    if not key or key.upper().startswith("PASTE_YOUR"):
        return _finding("config", "warning", "Gemini API key is missing or still a placeholder", "Set GEMINI_API_KEY in the local .env file or app settings.")
    where = {"dotenv": ".env", "env": "the environment"}.get(source, "config/api_keys.json")
    return _finding("config", "ok", f"Gemini API key is configured (from {where})")


# Pip name -> import name, where the two differ.
#
# A raw name-to-module guess gets most of these wrong (google-genai imports as
# google.genai, PySide6-WebEngine as PySide6.QtWebEngineWidgets), and a check
# that reports eleven false failures on every launch is a check nobody reads.
# Only list a pair when the import name genuinely differs and the module is real.
#
# PyQt6 is gone: the old HUD that needed it was deleted, and the NEXUS shell is
# PySide6. Listing it here would report a missing dependency on a healthy
# install.
_IMPORT_ALIASES = {
    "google-genai": "google.genai",
    "pillow": "PIL",
    "beautifulsoup4": "bs4",
    "pyside6": "PySide6",
    "pyside6-webengine": "PySide6.QtWebEngineWidgets",
    "opencv-python": "cv2",
    "python-pptx": "pptx",
    "pywin32": "win32api",
    "pymupdf": "fitz",
    "fpdf2": "fpdf",
    "pyyaml": "yaml",
    "python-dotenv": "dotenv",
    "speechrecognition": "speech_recognition",
    "pillow-heif": "pillow_heif",
    "python-multipart": "multipart",
    "pyperclip": "pyperclip",
    "duckduckgo-search": "duckduckgo_search",
    "ddgs": "ddgs",
}

# Names declared in requirements.txt.
#
# This used to delegate to setup.py's check_packages(). setup.py has been
# removed, and the diagnostics check runs on every launch (launch_jarvis.cmd
# calls `python -m core.diagnostics --fix`), so it must not depend on a file
# that is no longer there. Read the requirements file directly instead -- it
# is the single source of truth for what is declared either way.
def _requirement_names() -> list[str]:
    path = BASE_DIR / "requirements.txt"
    if not path.exists():
        return []
    names: list[str] = []
    try:
        for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw.split("#", 1)[0].strip()
            if not line or line.startswith("-"):
                continue
            # Drop version specifiers and environment markers, keep the name.
            name = re.split(r"[<>=!~\[; ]", line, 1)[0].strip()
            if name:
                names.append(name)
    except OSError:
        return []
    return names

# Which declared requirements are not importable.
#
# Only the package NAME is resolved, and a missing one is a warning rather
# than an error: requirements.txt lists optional plugin dependencies that
# JARVIS runs fine without, and failing the whole check over an absent
# extras package would train the user to ignore it.
def check_dependencies() -> Finding:
    if getattr(sys, "frozen", False):
        return _finding("dependencies", "ok", "Running from the packaged dependency bundle")
    missing = []
    for name in _requirement_names():
        module = _IMPORT_ALIASES.get(name.lower(), name.replace("-", "_"))
        try:
            found = importlib.util.find_spec(module) is not None
        except (ImportError, ValueError, AttributeError):
            # find_spec raises for names that are not importable *products* of
            # the package (e.g. a bare module name under a namespace package),
            # which is a clean miss, not a crash to report on.
            found = False
        if not found:
            missing.append(name)
    if missing:
        return _finding("dependencies", "warning",
                        "Not importable: " + ", ".join(missing),
                        "Install with: pip install -r requirements.txt")
    return _finding("dependencies", "ok", "All declared runtime dependencies are importable")


def check_secret_protection() -> Finding:
    if getattr(sys, "frozen", False):
        return _finding("secret_protection", "ok",
                        "Packaged build reads secrets from the separate user-data folder")
    ignore_file = BASE_DIR / ".gitignore"
    if not ignore_file.exists():
        return _finding("secret_protection", "error", "No .gitignore file protects local secrets", "Create a .gitignore with config/api_keys.json")
    try:
        rules = ignore_file.read_text(encoding="utf-8").splitlines()
    except OSError as error:
        return _finding("secret_protection", "error", f"Cannot read .gitignore: {error}")
    required = {"config/api_keys.json", "config/key_rotation_audit.json"}
    missing = sorted(rule for rule in required if rule not in rules and "config/" not in rules)
    if missing:
        return _finding("secret_protection", "error", "Secret paths are not ignored: " + ", ".join(missing), "Update .gitignore before committing.")
    return _finding("secret_protection", "ok", "Local API keys and rotation audit data are ignored")


def check_python_files() -> Finding:
    if getattr(sys, "frozen", False):
        return _finding("python_compile", "ok",
                        "Packaged modules are bytecode; source compilation runs in release QA")
    failures = []
    excluded_dirs = {"__pycache__", ".git", ".venv", ".build-venv", "venv",
                      "node_modules", "build", "dist", ".pytest_cache"}
    # Prune generated and dependency directories during traversal. A filter
    # inside Path.rglob still visits every vendored Python file, which made the
    # startup self-check spend minutes compiling PySide, OpenCV and node_modules.
    for current, directories, filenames in os.walk(BASE_DIR, topdown=True):
        directories[:] = sorted(name for name in directories
                                if name not in excluded_dirs)
        folder = Path(current)
        if "templates" in folder.parts:
            directories[:] = []
            continue
        for filename in filenames:
            if not filename.endswith(".py"):
                continue
            path = folder / filename
            try:
                py_compile.compile(str(path), doraise=True)
            except Exception as error:
                failures.append(f"{path.relative_to(BASE_DIR)}: {error}")
    if failures:
        return _finding("python_compile", "error", "\n".join(failures), "Fix the reported syntax or indentation errors.")
    return _finding("python_compile", "ok", "All Python files compile")


def check_plugins() -> Finding:
    try:
        from core.plugin_loader import discover_plugins
        registry = discover_plugins(BASE_DIR / "plugins", set(), logger=lambda _message: None)
        rows = registry.list_for_ui()
        broken = [row for row in rows if not row.get("valid")]
        if broken:
            return _finding("plugins", "warning", f"{len(broken)} plugin(s) failed validation", "Review plugin manager errors.")
        return _finding("plugins", "ok", f"{len(rows)} plugins discovered")
    except Exception as error:
        return _finding("plugins", "error", f"Plugin scan failed: {error}")


def check_resources() -> Finding:
    """Read a light system-memory snapshot; do not start a continuous sampler."""
    try:
        import psutil
        memory = psutil.virtual_memory()
        used = 100.0 - float(memory.available) / max(1, float(memory.total)) * 100.0
        if used >= 95:
            return _finding("resources", "warning",
                            f"System memory is under pressure ({used:.0f}% used)",
                            "Close memory-heavy apps or use a smaller local model.")
        return _finding("resources", "ok", f"System memory pressure is {used:.0f}%")
    except Exception:
        return _finding("resources", "warning", "System memory metrics are unavailable",
                        "Install psutil to enable resource checks.")


def apply_safe_fixes(findings: list[Finding]) -> list[Finding]:
    repaired = []
    root = USER_DATA_DIR if getattr(sys, "frozen", False) else BASE_DIR
    for relative in ("config", "logs", "memory"):
        path = root / relative
        if not path.exists():
            path.mkdir(parents=True, exist_ok=True)
            repaired.append(_finding(f"fix:{relative}", "fixed", f"Created {path}"))
    return repaired


def run_diagnostics(apply_fixes: bool = False) -> dict:
    findings = [
        check_python(), *check_paths(), check_config(), check_dependencies(),
        check_secret_protection(), check_python_files(), check_plugins(),
        check_resources(),
    ]
    repairs = apply_safe_fixes(findings) if apply_fixes else []
    return {"ok": not any(item.status == "error" for item in findings), "findings": [asdict(item) for item in findings], "repairs": [asdict(item) for item in repairs]}


def main() -> int:
    parser = argparse.ArgumentParser(description="Diagnose and safely repair JARVIS.")
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON")
    parser.add_argument("--fix", action="store_true", help="Apply safe housekeeping fixes")
    args = parser.parse_args()
    report = run_diagnostics(apply_fixes=args.fix)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        for item in report["findings"]:
            print(f"[{item['status'].upper():7}] {item['check']}: {item['message']}")
            if item["fix"]:
                print(f"          Fix: {item['fix']}")
        for item in report["repairs"]:
            print(f"[FIXED  ] {item['message']}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
