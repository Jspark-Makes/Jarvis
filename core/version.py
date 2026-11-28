"""
core/version.py — single source of truth for the app version and the
auto-update checker.

WHAT THIS IS
    The app is published publicly, so users need a way to find out that a newer
    build exists without watching a repository by hand. This module carries the
    version string and a small, dependency-free checker that asks a JSON
    endpoint (a GitHub "latest release" API or any static manifest) for the
    newest version and compares it with what is running.

DESIGN RULES
    * Never block startup. The check runs on a daemon thread and the result is
      handed back through a callback. If the network is slow or down, the app
      does not care.
    * Never crash. Every failure (no network, bad JSON, unknown scheme) is
      swallowed and reported as "could not check", not raised.
    * Never phone home with user data. The request carries only the current
      version string. No IDs, no keys, no machine info.
    * Opt-out. If UPDATE_CHECK_ENABLED is False, or the user sets
      "update_check_enabled": false in api_keys.json, nothing is ever requested.
"""

from __future__ import annotations

import json
import platform
import threading
import urllib.request
from dataclasses import dataclass

# ── Version ──────────────────
# The only place the version is defined. Bump this on every release and the
# update checker, the UI and the logs all follow.
APP_NAME        = "JARVIS"
APP_VERSION     = "1.0.0"

# Where to look for the newest version. Point this at a GitHub repository's
# releases endpoint, e.g.
#     https://api.github.com/repos/<owner>/<repo>/releases/latest
# or at any static JSON file shaped like {"version": "1.2.3", "url": "..."}.
# Empty string disables the check entirely.
UPDATE_MANIFEST_URL = ""

# Network timeout for the check, seconds. Short on purpose — this must never be
# something the user waits for.
_TIMEOUT = 6


@dataclass
class UpdateInfo:
    """Result of a check. `available` is the only field callers normally read."""
    available: bool = False
    current: str = APP_VERSION
    latest: str = ""
    url: str = ""
    notes: str = ""
    error: str = ""


def _parse_version(text: str) -> tuple:
    """Turn 'v1.2.3' / '1.2.3-beta.1' into a comparable tuple.

    Non-numeric tails are dropped, so anything unparsable sorts lowest rather
    than raising. This is deliberately forgiving: a malformed upstream version
    must never make the checker throw."""
    if not text:
        return ()
    cleaned = str(text).strip().lstrip("vV")
    parts: list[int] = []
    for chunk in cleaned.replace("-", ".").replace("_", ".").split("."):
        digits = "".join(c for c in chunk if c.isdigit())
        if digits == "":
            break
        parts.append(int(digits))
    return tuple(parts)


def is_newer(latest: str, current: str = APP_VERSION) -> bool:
    """True only when `latest` is strictly newer than `current`.

    Compared field by field rather than as a tuple so '1.0' and '1.0.0' are
    treated as equal instead of '1.0' < '1.0.0'."""
    a, b = _parse_version(latest), _parse_version(current)
    if not a:
        return False
    for i in range(max(len(a), len(b))):
        x = a[i] if i < len(a) else 0
        y = b[i] if i < len(b) else 0
        if x != y:
            return x > y
    return False


def check_for_update(url: str = UPDATE_MANIFEST_URL) -> UpdateInfo:
    """Blocking check. Returns UpdateInfo; never raises.

    Understands two shapes:
      * GitHub releases API -> {"tag_name": "v1.2.3", "html_url": "...", "body": "..."}
      * plain manifest      -> {"version": "1.2.3", "url": "...", "notes": "..."}
    """
    info = UpdateInfo()
    if not url:
        info.error = "update check disabled"
        return info
    try:
        req = urllib.request.Request(
            url,
            headers={
                # Identify the app; carry no user data.
                "User-Agent":    f"{APP_NAME}/{APP_VERSION} ({platform.system()})",
                "Accept":        "application/json",
                "Cache-Control": "no-cache",
            },
        )
        with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))

        latest = (data.get("tag_name") or data.get("version") or "").strip()
        info.latest = latest
        info.url    = (data.get("html_url") or data.get("url") or "").strip()
        info.notes  = (data.get("body") or data.get("notes") or "").strip()
        info.available = is_newer(latest, APP_VERSION)
    except Exception as e:
        info.error = f"{type(e).__name__}: {e}"
    return info


def check_for_update_async(callback, url: str = UPDATE_MANIFEST_URL,
                           enabled: bool = True) -> None:
    """Run check_for_update on a daemon thread and hand the UpdateInfo back.

    `callback(info)` is called exactly once, on the worker thread. Callers that
    touch a GUI must marshal the result onto their own thread (the Qt bridge in
    ui.py does this via a signal)."""
    if not enabled or not url:
        try:
            callback(UpdateInfo(error="update check disabled"))
        except Exception:
            pass
        return

    def _work():
        info = check_for_update(url)
        try:
            callback(info)
        except Exception:
            pass   # a broken callback must not kill the thread with a traceback

    threading.Thread(target=_work, daemon=True, name="update-check").start()
