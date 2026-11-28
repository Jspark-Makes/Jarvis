"""Opt-in-channel update checks and checksum-verified Windows installer downloads."""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import requests

from core.paths import USER_DATA_DIR, data_path
from jarvis.version import __version__

_CONFIG = USER_DATA_DIR / "config" / "update.json"
_lock = threading.RLock()
_last_check: dict = {}
_download: dict = {"status": "idle", "progress": 0, "path": ""}
_VERSION_RE = re.compile(r"^v?(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-([0-9A-Za-z.-]+))?$")


def _settings() -> dict:
    try:
        value = json.loads(_CONFIG.read_text(encoding="utf-8-sig"))
        if isinstance(value, dict):
            channel = value.get("channel", "stable")
            if channel not in {"stable", "beta", "development"}:
                channel = "stable"
            return {"channel": channel,
                    "auto_check": value.get("auto_check") is not False}
    except (OSError, ValueError):
        pass
    return {"channel": "stable", "auto_check": True}


def settings() -> dict:
    return {"ok": True, **_settings(), "installed_version": __version__,
            "repository_configured": bool(_repository())}


def _repository() -> str:
    configured = os.environ.get("JARVIS_GITHUB_REPOSITORY", "").strip()
    if configured:
        return configured
    root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
    try:
        value = json.loads((root / "config" / "release.json").read_text(encoding="utf-8-sig"))
        return str(value.get("repository") or "").strip()
    except (OSError, ValueError, AttributeError):
        return ""


def save_settings(channel: str, auto_check: bool) -> dict:
    channel = str(channel or "").lower()
    if channel not in {"stable", "beta", "development"}:
        return {"ok": False, "error": "Choose stable, beta, or development."}
    _CONFIG.parent.mkdir(parents=True, exist_ok=True)
    _CONFIG.write_text(json.dumps({"channel": channel, "auto_check": bool(auto_check)},
                                  indent=2), encoding="utf-8")
    return settings()


def _version_key(value: str) -> tuple:
    match = _VERSION_RE.match(str(value or ""))
    if not match:
        raise ValueError("invalid semantic version")
    major, minor, patch, prerelease = match.groups()
    return int(major), int(minor), int(patch), 1 if not prerelease else 0, prerelease or ""


def check() -> dict:
    global _last_check
    config = _settings()
    repo = _repository().strip("/")
    checked = datetime.now(timezone.utc).isoformat()
    if not repo or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
        result = {"ok": True, "available": False, "status": "release_source_not_configured",
                  "message": "Update checks are ready, but JARVIS_GITHUB_REPOSITORY is not configured.",
                  "installed_version": __version__, "last_checked": checked}
        with _lock:
            _last_check = result
        return result
    if config["channel"] == "development":
        result = {"ok": True, "available": False, "status": "development_channel",
                  "message": "Development builds are never installed automatically.",
                  "installed_version": __version__, "last_checked": checked}
        with _lock:
            _last_check = result
        return result
    try:
        endpoint = f"https://api.github.com/repos/{repo}/releases"
        response = requests.get(endpoint, timeout=(3, 6),
                                headers={"Accept": "application/vnd.github+json"})
        response.raise_for_status()
        releases = response.json()
        if not isinstance(releases, list):
            raise ValueError("release service returned an invalid response")
        candidates = [item for item in releases if isinstance(item, dict)
                      and not item.get("draft") and
                      (config["channel"] == "beta" or not item.get("prerelease"))]
        candidates.sort(key=lambda item: _version_key(str(item.get("tag_name", ""))),
                        reverse=True)
        latest = candidates[0] if candidates else None
        if not latest:
            result = {"ok": True, "available": False, "status": "no_release",
                      "message": "No published release is available for this channel.",
                      "installed_version": __version__, "last_checked": checked}
        else:
            assets = latest.get("assets") or []
            manifest_asset = next((item for item in assets
                                   if item.get("name") == "jarvis-update.json"), None)
            if not manifest_asset:
                raise ValueError("latest release does not include its checksum manifest")
            if urlparse(str(manifest_asset.get("browser_download_url") or "")).hostname != "github.com":
                raise ValueError("release manifest is not hosted on github.com")
            manifest_response = requests.get(manifest_asset["browser_download_url"],
                                             timeout=(3, 6))
            manifest_response.raise_for_status()
            manifest = json.loads(manifest_response.content.decode("utf-8-sig"))
            version = str(manifest.get("version") or latest.get("tag_name") or "").lstrip("v")
            newer = _version_key(version) > _version_key(__version__)
            result = {"ok": True, "available": newer, "status": "update_available" if newer else "up_to_date",
                      "message": "A verified installer is available." if newer else "JARVIS is up to date.",
                      "installed_version": __version__, "latest_version": version,
                      "release_notes": str(manifest.get("release_notes") or latest.get("body") or "")[:12000],
                      "download_url": str(manifest.get("download_url") or ""),
                      "sha256": str(manifest.get("sha256") or "").lower(),
                      "size": int(manifest.get("size") or 0),
                      "signature_url": str(manifest.get("signature_url") or ""),
                      "published_at": latest.get("published_at", ""),
                      "last_checked": checked}
            if newer and (not result["sha256"] or not re.fullmatch(r"[a-f0-9]{64}", result["sha256"])):
                raise ValueError("release checksum is missing or invalid")
            if newer and urlparse(result["download_url"]).scheme != "https":
                raise ValueError("installer download must use HTTPS")
            if newer and urlparse(result["download_url"]).hostname not in {
                    "github.com", "objects.githubusercontent.com",
                    "release-assets.githubusercontent.com"}:
                raise ValueError("installer host is not an approved GitHub Releases host")
    except Exception as exc:
        result = {"ok": False, "available": False, "status": "check_failed",
                  "message": f"Update check failed safely: {type(exc).__name__}: {exc}",
                  "installed_version": __version__, "last_checked": checked}
    with _lock:
        _last_check = result
    return result


def status() -> dict:
    with _lock:
        return {"ok": True, **settings(), "latest": dict(_last_check),
                "download": dict(_download)}


def download() -> dict:
    global _download
    with _lock:
        latest = dict(_last_check)
    if not latest.get("ok") or not latest.get("available"):
        return {"ok": False, "error": "Check for an available update before downloading."}
    url, expected = latest.get("download_url", ""), latest.get("sha256", "")
    if urlparse(url).scheme != "https" or not re.fullmatch(r"[a-f0-9]{64}", expected):
        return {"ok": False, "error": "The release URL or checksum did not pass validation."}
    out = data_path("downloads", f"JARVIS-Setup-{latest['latest_version']}.exe")
    with _lock:
        _download = {"status": "downloading", "progress": 0,
                     "path": "", "size": int(latest.get("size") or 0)}
    try:
        with requests.get(url, stream=True, timeout=(5, 20)) as response:
            response.raise_for_status()
            if urlparse(response.url).scheme != "https" or urlparse(response.url).hostname not in {
                    "github.com", "objects.githubusercontent.com",
                    "release-assets.githubusercontent.com"}:
                raise ValueError("download redirected to an unapproved host")
            digest, size = hashlib.sha256(), 0
            total = int(response.headers.get("Content-Length") or latest.get("size") or 0)
            with out.open("wb") as stream:
                for block in response.iter_content(256 * 1024):
                    if not block:
                        continue
                    size += len(block)
                    if size > 2_000_000_000:
                        raise ValueError("installer exceeds the 2 GB safety limit")
                    digest.update(block)
                    stream.write(block)
                    with _lock:
                        _download.update(
                            progress=min(99, int(size * 100 / total)) if total else 0,
                            size=size)
        actual = digest.hexdigest()
        if actual != expected:
            out.unlink(missing_ok=True)
            raise ValueError("installer SHA-256 does not match the release manifest")
        with _lock:
            _download = {"status": "verified", "progress": 100, "path": str(out),
                         "size": size, "sha256": actual}
        return {"ok": True, **_download}
    except Exception as exc:
        with _lock:
            _download = {"status": "failed", "progress": 0, "path": ""}
        try:
            out.unlink(missing_ok=True)
        except OSError:
            pass
        return {"ok": False, "error": f"Download failed safely: {type(exc).__name__}: {exc}"}


def start_download() -> dict:
    with _lock:
        if _download.get("status") == "downloading":
            return {"ok": True, "message": "Download is already in progress."}

    def worker():
        result = download()
        if not result.get("ok"):
            with _lock:
                _download["error"] = str(result.get("error") or "Download failed.")

    threading.Thread(target=worker, daemon=True, name="jarvis-update-download").start()
    return {"ok": True, "status": "downloading",
            "message": "Installer download started; SHA-256 is checked before it becomes available."}


def install() -> dict:
    if not getattr(sys, "frozen", False) or os.name != "nt":
        return {"ok": False, "error": "Installer launch is available only from the packaged Windows build."}
    with _lock:
        path = Path(_download.get("path") or "")
        expected = _download.get("sha256", "")
    if not path.is_file() or not expected:
        return {"ok": False, "error": "No downloaded installer passed checksum verification."}
    digest = hashlib.sha256()
    try:
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
    except OSError as exc:
        return {"ok": False, "error": f"Cannot verify downloaded installer: {exc}"}
    if digest.hexdigest() != expected:
        return {"ok": False, "error": "Downloaded installer checksum changed after verification."}
    try:
        escaped = str(path).replace("'", "''")
        signature = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
             f"(Get-AuthenticodeSignature -LiteralPath '{escaped}').Status.ToString()"],
            capture_output=True, text=True, timeout=10)
        state = signature.stdout.strip().splitlines()[-1] if signature.stdout.strip() else ""
        if signature.returncode != 0 or state not in {"Valid", "NotSigned"}:
            return {"ok": False, "error": "Windows Authenticode reported an invalid or unreadable installer signature."}
    except (OSError, subprocess.SubprocessError):
        return {"ok": False, "error": "Windows could not verify the installer signature status."}
    # The signed-by-checksum installer is launched separately. Inno Setup closes
    # the current app; user data is outside the install folder and is preserved.
    try:
        os.startfile(str(path))  # type: ignore[attr-defined]
        return {"ok": True, "message": "Installer opened. Follow its prompts; JARVIS data remains in Local AppData."}
    except OSError as exc:
        return {"ok": False, "error": f"Could not open the installer: {exc}"}
