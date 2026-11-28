"""Stable resource and writable user-data paths for source and packaged builds."""
from __future__ import annotations

import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
RESOURCE_ROOT = Path(getattr(sys, "_MEIPASS", PROJECT_ROOT)).resolve()


def user_data_dir() -> Path:
    override = os.environ.get("JARVIS_USER_DATA_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    if getattr(sys, "frozen", False):
        base = Path(os.environ.get("LOCALAPPDATA") or
                    Path.home() / "AppData" / "Local")
        return base / "JARVIS"
    return PROJECT_ROOT


USER_DATA_DIR = user_data_dir()


def data_path(*parts: str) -> Path:
    path = USER_DATA_DIR.joinpath(*parts)
    path.parent.mkdir(parents=True, exist_ok=True)
    return path
