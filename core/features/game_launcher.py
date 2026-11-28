# Find and launch games across the storefronts this machine actually has.

#Discovery is read-only and cached: every registry probe and shortcut scan is
#skipped for five minutes after a successful pass, so a voice command never
#stalls the audio loop on a slow disk.

from __future__ import annotations
import json
import logging
import os
import platform
import re
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger(__name__)


@dataclass
class Game:
    name: str
    platform: str
    app_id: str = ""
    install_path: str = ""
    launch_cmd: list = field(default_factory=list)


class GameLauncher:
    def __init__(self) -> None:
        self.system = platform.system()
        self._cache: list[Game] = []
        self._cache_ts = 0.0
        self._cache_ttl = 300.0

    # ── discovery ──
    def list_games(self, refresh: bool = False) -> list[Game]:
        if not refresh and self._cache and time.time() - self._cache_ts < self._cache_ttl:
            return self._cache
        games: list[Game] = []
        try:
            if self.system == "Windows":
                games += self._steam()
                games += self._epic()
                games += self._gog()
                games += self._xbox()
                games += self._battlenet()
                games += self._start_menu()
            elif self.system == "Darwin":
                games += self._steam()
                games += self._mac_apps()
            else:
                games += self._steam()
                games += self._linux_desktop()
        except Exception:
            log.exception("Game discovery partially failed")
        self._cache = games
        self._cache_ts = time.time()
        return games

    def _steam_root(self) -> Path | None:
        try:
            if self.system == "Windows":
                import winreg
                key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam")
                path, _ = winreg.QueryValueEx(key, "SteamPath")
                root = Path(path)
                return root if root.exists() else None
            if self.system == "Darwin":
                root = Path.home() / "Library/Application Support/Steam"
                return root if root.exists() else None
            for candidate in (Path.home() / ".steam/steam",
                              Path.home() / ".local/share/Steam"):
                if candidate.exists():
                    return candidate
        except Exception:
            return None
        return None

    def _steam(self) -> list[Game]:
        root = self._steam_root()
        if not root:
            return []
        libraries = [root]
        vdf = root / "steamapps" / "libraryfolders.vdf"
        if vdf.exists():
            try:
                text = vdf.read_text(errors="ignore")
                for match in re.finditer(r'"path"\s+"([^"]+)"', text):
                    libraries.append(Path(match.group(1).replace("\\\\", "\\")))
            except Exception:
                pass
        games: list[Game] = []
        for library in libraries:
            apps = library / "steamapps"
            if not apps.exists():
                continue
            for manifest in apps.glob("appmanifest_*.acf"):
                try:
                    content = manifest.read_text(errors="ignore")
                except Exception:
                    continue
                name = re.search(r'"name"\s+"([^"]+)"', content)
                app_id = re.search(r'"appid"\s+"(\d+)"', content)
                if name and app_id:
                    games.append(Game(name=name.group(1), platform="steam",
                                      app_id=app_id.group(1),
                                      launch_cmd=[f"steam://rungameid/{app_id.group(1)}"]))
        return games

    def _epic(self) -> list[Game]:
        manifest_dir = Path("C:/ProgramData/Epic/EpicGamesLauncher/Data/Manifests")
        if not manifest_dir.exists():
            return []
        games: list[Game] = []
        for item in manifest_dir.glob("*.item"):
            try:
                data = json.loads(item.read_text(encoding="utf-8"))
            except Exception:
                continue
            name = data.get("DisplayName") or data.get("MandatoryAppFolderName") or ""
            if not name:
                continue
            app_name = data.get("AppName", "")
            games.append(Game(
                name=name, platform="epic", app_id=app_name,
                install_path=data.get("InstallLocation", ""),
                launch_cmd=[f"com.epicgames.launcher://apps/{app_name}?action=launch"]))
        return games

    def _gog(self) -> list[Game]:
        try:
            import winreg
            key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                                 r"SOFTWARE\WOW6432Node\GOG.com\Games")
        except Exception:
            return []
        games: list[Game] = []
        index = 0
        while True:
            try:
                sub = winreg.EnumKey(key, index)
            except OSError:
                break
            index += 1
            try:
                handle = winreg.OpenKey(key, sub)
                name, _ = winreg.QueryValueEx(handle, "gameName")
                exe, _ = winreg.QueryValueEx(handle, "exe")
                games.append(Game(name=name, platform="gog", launch_cmd=[exe],
                                  install_path=str(Path(exe).parent)))
            except Exception:
                continue
        return games

    def _xbox(self) -> list[Game]:
        script = ("Get-StartApps | Where-Object { $_.Name -match "
                  "'Gaming|Game|Xbox' } | Select-Object Name, AppID | ConvertTo-Json")
        try:
            out = subprocess.check_output(["powershell", "-NoProfile", "-Command", script],
                                          text=True, timeout=25)
        except Exception:
            return []
        try:
            data = json.loads(out) if out.strip() else []
        except Exception:
            return []
        if isinstance(data, dict):
            data = [data]
        return [Game(name=d.get("Name", ""), platform="xbox", app_id=d.get("AppID", ""),
                     launch_cmd=[f"shell:AppsFolder\\{d.get('AppID', '')}"])
                for d in data if d.get("Name")]

    def _battlenet(self) -> list[Game]:
        try:
            import winreg
            key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                                 r"SOFTWARE\WOW6432Node\Blizzard Entertainment")
        except Exception:
            return []
        wanted = ("world of warcraft", "diablo", "overwatch", "starcraft", "hearthstone")
        games: list[Game] = []
        index = 0
        while True:
            try:
                sub = winreg.EnumKey(key, index)
            except OSError:
                break
            index += 1
            if sub.lower().startswith(wanted):
                games.append(Game(name=sub, platform="battlenet"))
        return games

    def _start_menu(self) -> list[Game]:
        "Last resort: shortcut names that look like games but are not launchers."
        root = Path.home() / "AppData" / "Roaming" / "Microsoft" / "Windows" / "Start Menu" / "Programs"
        if not root.exists():
            return []
        skip = ("uninstall", "readme", "website", "manual", "editor", "server")
        games: list[Game] = []
        for link in root.rglob("*.lnk"):
            name = link.stem
            lowered = name.lower()
            if any(word in lowered for word in skip):
                continue
            games.append(Game(name=name, platform="local", launch_cmd=[str(link)]))
        return games

    def _mac_apps(self) -> list[Game]:
        games: list[Game] = []
        for folder in (Path("/Applications"), Path.home() / "Applications"):
            if not folder.exists():
                continue
            for app in folder.glob("*.app"):
                games.append(Game(name=app.stem, platform="local",
                                  launch_cmd=["open", "-a", str(app)]))
        return games

    def _linux_desktop(self) -> list[Game]:
        games: list[Game] = []
        for folder in (Path("/usr/share/applications"),
                       Path.home() / ".local/share/applications"):
            if not folder.exists():
                continue
            for entry in folder.glob("*.desktop"):
                try:
                    text = entry.read_text(errors="ignore")
                except Exception:
                    continue
                if "Game" not in text and "game" not in text:
                    continue
                name = re.search(r"^Name=(.+)$", text, re.MULTILINE)
                if name:
                    games.append(Game(name=name.group(1).strip(), platform="local",
                                      launch_cmd=["gtk-launch", entry.stem]))
        return games

    # ── search + launch ──
    def find_game(self, query: str) -> Game | None:
        q = (query or "").lower().strip()
        if not q:
            return None
        games = self.list_games()
        for game in games:
            if game.name.lower() == q:
                return game
        for game in games:
            if q in game.name.lower():
                return game
        words = {w for w in q.split() if len(w) > 2}
        best, best_score = None, 0
        for game in games:
            score = len(words & set(game.name.lower().split()))
            if score > best_score:
                best, best_score = game, score
        return best if best_score else None

    def launch(self, game: Game) -> bool:
        try:
            cmd = game.launch_cmd or []
            if game.platform == "steam":
                if self.system == "Windows":
                    os.startfile(cmd[0]); return True
                subprocess.Popen(["open" if self.system == "Darwin" else "xdg-open", cmd[0]])
                return True
            if game.platform == "epic":
                os.startfile(cmd[0]); return True
            if game.platform == "xbox":
                subprocess.Popen(["explorer.exe", cmd[0]]); return True
            if cmd:
                if str(cmd[0]).lower().endswith(".lnk"):
                    os.startfile(cmd[0])
                else:
                    subprocess.Popen(cmd)
                return True
            return False
        except Exception:
            log.exception("Launch failed for %s", game.name)
            return False

    # ── command handling ──
    _PREFIXES = ("i want to play ", "open game ", "play the game ", "play ",
                 "launch ", "start the game ", "start ")

    def handle_command(self, text: str) -> str:
        lowered = text.lower().strip()
        query = text.strip()
        for prefix in self._PREFIXES:
            if lowered.startswith(prefix):
                query = text[len(prefix):].strip()
                break
        if not query:
            return "Which game?"
        game = self.find_game(query)
        if not game:
            return f"I could not find '{query}' on this machine. Ask me to list games."
        return f"Launching {game.name}." if self.launch(game) else f"I found {game.name} but could not launch it."

    def games_for_ui(self, limit: int = 60) -> list[dict]:
        return [{"name": g.name, "platform": g.platform}
                for g in sorted(self.list_games(), key=lambda x: (x.platform, x.name))[:limit]]

    def list_games_text(self) -> str:
        games = self.list_games()
        if not games:
            return "No games found on this machine."
        grouped: dict[str, list[str]] = {}
        for game in games:
            grouped.setdefault(game.platform, []).append(game.name)
        lines = []
        for platform_name, names in sorted(grouped.items()):
            lines.append(f"{platform_name.upper()} ({len(names)})")
            for name in sorted(names)[:40]:
                lines.append(f"  - {name}")
        return "\n".join(lines)


game_launcher = GameLauncher()
