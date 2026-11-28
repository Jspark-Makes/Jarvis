# Desktop wallpaper control: set by file, search, or generated image.

#Sources are tried in order of quality, and every failure is survivable: if the
#network is down and no local image matches, the previous wallpaper is left alone
#rather than being replaced with a broken file.

#No API key is required for the default path (Unsplash source endpoint).

from __future__ import annotations
import hashlib
import logging
import platform
import random
import subprocess
import threading
import time
from pathlib import Path

import requests

from core.features import rules_store

log = logging.getLogger(__name__)

from core.paths import USER_DATA_DIR

BASE_DIR = Path(__file__).resolve().parents[2]
CACHE_DIR = USER_DATA_DIR / "data" / "wallpapers"
CACHE_DIR.mkdir(parents=True, exist_ok=True)

# Used by the rotation feature: time of day -> a description worth looking at.
TIME_OF_DAY_POOL = {
    "morning":   ["sunrise over mountains", "misty forest at dawn", "golden field at sunrise"],
    "afternoon": ["bright minimal landscape", "clear blue ocean", "green rolling hills"],
    "evening":   ["sunset over water", "warm desert dusk", "city skyline at golden hour"],
    "night":     ["starry night sky", "aurora over fjord", "neon cyberpunk city at night"],
}
# Mood -> palette, so the mind can react to its own state.
MOOD_POOL = {
    "attentive": ["clean geometric minimal", "calm blue gradient", "sharp mountains"],
    "focused":   ["dark minimal workspace", "deep space nebula", "monochrome architecture"],
    "curious":   ["vibrant abstract shapes", "colorful nebula", "macro nature patterns"],
    "cautious":  ["soft muted landscape", "quiet foggy forest", "muted desert"],
    "idle":      ["ambient abstract gradient", "slow clouds", "gentle ocean horizon"],
}


class WallpaperManager:
    def __init__(self) -> None:
        self.system = platform.system()
        self._lock = threading.Lock()
        cfg = rules_store.section("wallpaper")
        self.rotation_enabled = bool(cfg.get("rotation_enabled", False))
        self.rotation_hours = float(cfg.get("rotation_hours", 1.0) or 1.0)
        self.last_query = str(cfg.get("last_query", ""))
        self._last_change = float(cfg.get("last_change", 0) or 0)

    # ── setters ──
    def set_from_file(self, path: Path) -> bool:
        path = Path(path)
        if not path.exists() or path.stat().st_size < 1024:
            return False
        if self.system == "Windows":
            ok = self._set_windows(path)
        elif self.system == "Darwin":
            ok = self._set_macos(path)
        else:
            ok = self._set_linux(path)
        if ok:
            self._last_change = time.time()
            rules_store.update_section("wallpaper", last_change=self._last_change)
        return ok

    def _set_windows(self, path: Path) -> bool:
        try:
            import ctypes
            SPI_SETDESKWALLPAPER = 20
            SPIF_UPDATEINIFILE = 0x01
            SPIF_SENDCHANGE = 0x02
            return bool(ctypes.windll.user32.SystemParametersInfoW(
                SPI_SETDESKWALLPAPER, 0, str(path.resolve()),
                SPIF_UPDATEINIFILE | SPIF_SENDCHANGE))
        except Exception:
            log.exception("Windows wallpaper failed")
            return False

    def _set_macos(self, path: Path) -> bool:
        try:
            script = (f'tell application "System Events" to tell every desktop '
                      f'to set picture to "{path.resolve()}"')
            subprocess.check_call(["osascript", "-e", script], timeout=6)
            return True
        except Exception:
            log.exception("macOS wallpaper failed")
            return False

    def _set_linux(self, path: Path) -> bool:
        target = f"file://{path.resolve()}"
        attempts = [
            ["gsettings", "set", "org.gnome.desktop.background", "picture-uri", target],
            ["gsettings", "set", "org.gnome.desktop.background", "picture-uri-dark", target],
            ["feh", "--bg-fill", str(path.resolve())],
            ["xfconf-query", "-c", "xfce4-desktop", "-p",
             "/backdrop/screen0/monitor0/workspace0/last-image", "-s", str(path.resolve())],
        ]
        for cmd in attempts:
            try:
                subprocess.check_call(cmd, timeout=6,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return True
            except Exception:
                continue
        return False

    # ── sourcers ──
    def _download(self, url: str, stem: str, params: dict | None = None) -> Path | None:
        try:
            response = requests.get(url, params=params, timeout=25, allow_redirects=True)
            response.raise_for_status()
            if len(response.content) < 4096:
                return None
            content_type = response.headers.get("content-type", "")
            ext = "png" if "png" in content_type else "jpg"
            path = CACHE_DIR / f"{stem}.{ext}"
            path.write_bytes(response.content)
            return path
        except Exception:
            log.info("Wallpaper fetch failed for %s", url)
            return None

    def search_unsplash(self, query: str) -> Path | None:
        "No API key required: the source endpoint redirects to a real photo."
        stem = hashlib.md5(query.encode("utf-8")).hexdigest()[:12]
        return self._download(f"https://source.unsplash.com/1920x1080/?{query}", f"uns_{stem}")

    def search_wallhaven(self, query: str) -> Path | None:
        try:
            response = requests.get(
                "https://wallhaven.cc/api/v1/search",
                params={"q": query, "purity": "100", "categories": "111",
                        "sorting": "relevance", "atleast": "1920x1080"},
                timeout=20)
            response.raise_for_status()
            items = response.json().get("data") or []
            if not items:
                return None
            top = items[0]
            image_url = top.get("path", "")
            if not image_url:
                return None
            return self._download(image_url, f"wh_{top.get('id', int(time.time()))}")
        except Exception:
            log.info("Wallhaven unavailable")
            return None

    def generate_with_ai(self, prompt: str) -> Path | None:
        "Optional. Only runs when an image key is configured."
        import os
        key = os.environ.get("OPENAI_API_KEY", "").strip()
        if not key:
            return None
        try:
            response = requests.post(
                "https://api.openai.com/v1/images/generations",
                headers={"Authorization": f"Bearer {key}"},
                json={"model": "dall-e-3",
                      "prompt": f"desktop wallpaper, 16:9, high quality, {prompt}",
                      "size": "1792x1024", "n": 1},
                timeout=90)
            response.raise_for_status()
            image_url = response.json()["data"][0]["url"]
            return self._download(image_url, f"ai_{int(time.time())}")
        except Exception:
            log.info("AI wallpaper unavailable")
            return None

    def resolve_image(self, query: str) -> Path | None:
        "Best-effort: generated image, then Unsplash, then Wallhaven."
        return (self.generate_with_ai(query)
                or self.search_unsplash(query)
                or self.search_wallhaven(query))

    # ── command handling ──
    _PREFIXES = (
        "set wallpaper to ", "set my wallpaper to ", "set the wallpaper to ",
        "change my wallpaper to ", "change the wallpaper to ", "change wallpaper to ",
        "put a wallpaper of ", "wallpaper of a ", "wallpaper of ", "wallpaper with ",
        "generate a wallpaper of ", "generate wallpaper of ",
        "wallpaper from unsplash: ", "new wallpaper ", "set my background to ",
        "change my background to ", "put a ", "make my background ",
    )

    def extract_query(self, text: str) -> str:
        stripped = text.strip()
        lowered = stripped.lower()
        for prefix in self._PREFIXES:
            if lowered.startswith(prefix):
                remainder = stripped[len(prefix):].strip()
                if remainder.lower().startswith("on my desktop"):
                    remainder = remainder[len("on my desktop"):].strip()
                return remainder
        return stripped

    def handle_command(self, text: str) -> str:
        query = self.extract_query(text)
        if not query:
            return "What should the wallpaper look like?"
        return self.apply(query)

    def apply(self, query: str) -> str:
        with self._lock:
            path = self.resolve_image(query)
            if not path:
                return f"I could not find or fetch a wallpaper for '{query}'."
            if not self.set_from_file(path):
                return "I found the image but could not apply it to the desktop."
            self.last_query = query
            rules_store.update_section("wallpaper", last_query=query)
            return f"Wallpaper changed to '{query}'."

    # ── rotation ──
    def enable_rotation(self, hours: float = 1.0) -> str:
        self.rotation_enabled = True
        self.rotation_hours = max(0.25, float(hours or 1.0))
        rules_store.update_section("wallpaper", rotation_enabled=True,
                                   rotation_hours=self.rotation_hours)
        return f"Wallpaper rotation on, every {self.rotation_hours:g} hour(s)."

    def disable_rotation(self) -> str:
        self.rotation_enabled = False
        rules_store.update_section("wallpaper", rotation_enabled=False)
        return "Wallpaper rotation off."

    def due_for_rotation(self) -> bool:
        if not self.rotation_enabled:
            return False
        return (time.time() - self._last_change) >= self.rotation_hours * 3600

    def rotate(self, reason: str = "") -> str:
        "Pick a query from the current time of day (or a mood) and apply it."
        pool = TIME_OF_DAY_POOL.get(_time_of_day(), TIME_OF_DAY_POOL["afternoon"])
        if reason and reason in MOOD_POOL:
            pool = MOOD_POOL[reason]
        query = random.choice(pool)
        return self.apply(query)


def _time_of_day(hour: int | None = None) -> str:
    from datetime import datetime
    hour = datetime.now().hour if hour is None else hour
    if 5 <= hour < 12:
        return "morning"
    if 12 <= hour < 17:
        return "afternoon"
    if 17 <= hour < 21:
        return "evening"
    return "night"


wallpaper_manager = WallpaperManager()
