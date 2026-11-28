# Voice/text -> feature router for calls, wallpaper and games.

#Returns a spoken string when it handled the request, or None so the caller
#falls through to the normal model. It never places a call and never sends a
#message to a third party: those stay behind the confirmation gate.

from __future__ import annotations
import re

from core.features.call_manager import call_manager
from core.features.game_launcher import game_launcher
from core.features.wallpaper import wallpaper_manager


class CommandRouter:
    def route(self, text: str) -> str | None:
        if not text or not text.strip():
            return None
        raw = text.strip()
        t = raw.lower()

        # VYNEX controls its existing music engine through the authenticated
        # localhost bridge. Music phrases stay available while cloud AI is down.
        try:
            from core.features.vynex import route_command as _vynex_route
            music_result = _vynex_route(raw)
            if music_result is not None:
                return music_result
        except Exception as _music_error:
            print(f"[VYNEX] {_music_error}")

        # Explicit desktop-use phrases are handled locally through Windows UI
        # Automation and the configured localhost Ollama model.
        try:
            from core.features.computer_use.desktop import route_command as _desktop_route
            desktop_result = _desktop_route(raw)
            if desktop_result is not None:
                return desktop_result
        except Exception as _desktop_error:
            print(f"[ComputerUse] {_desktop_error}")

        # Exact, locally discovered application shortcuts are resolved without
        # a Gemini/Ollama request. Unknown or ambiguous names fall through.
        try:
            from launcher.services import route_launcher_command
            app_result = route_launcher_command(raw)
            if app_result is not None:
                return app_result
        except Exception as _launcher_error:
            print(f"[Launcher] {_launcher_error}")

        # ── calls ──
        if self._has(t, ("auto reply status", "auto-reply status", "call status",
                         "what's my call rule", "what is my call rule")):
            return call_manager.status()
        if self._has(t, ("stop replying", "stop auto", "disable auto", "disable auto-reply",
                         "turn off auto reply", "turn off auto-reply",
                         "answer calls normally", "stop auto reply")):
            return call_manager.stop_auto_reply()
        if self._has(t, ("clear call rules", "clear per-contact", "forget call rules")):
            return call_manager.clear_contact_rules()

        bulk = self._extract_bulk_rule(raw)
        if bulk:
            return call_manager.add_contact_rule(*bulk)

        message = self._extract_call_message(raw)
        if message:
            return call_manager.set_auto_reply(message)

        # ── wallpaper ──
        if self._has(t, ("wallpaper rotation", "rotate wallpaper", "rotate my wallpaper")):
            if self._has(t, ("stop", "disable", "off", "cancel")):
                return wallpaper_manager.disable_rotation()
            hours = self._extract_hours(t)
            return wallpaper_manager.enable_rotation(hours)
        if self._has(t, ("wallpaper", "background image", "change my background",
                         "set my background", "desktop picture")):
            return wallpaper_manager.handle_command(raw)

        # ── games ──
        if self._has(t, ("list games", "what games", "show games", "which games",
                         "my games")):
            return game_launcher.list_games_text()
        if self._has(t, ("play ", "launch ", "start game", "open game", "run ")):
            return game_launcher.handle_command(raw)

        return None

    # ── helpers ──
    @staticmethod
    def _has(text: str, phrases) -> bool:
        return any(p in text for p in phrases)

    @staticmethod
    def _extract_hours(text: str) -> float:
        match = re.search(r"every (\d+(?:\.\d+)?) ?(hour|hours|h)", text)
        if match:
            return float(match.group(1))
        return 1.0

    @staticmethod
    def _extract_call_message(text: str) -> str | None:
        patterns = (
            r"if (?:a |any )?call (?:comes|rings)[,]? (?:say|tell them|reply|answer)[ ]+(.+)",
            r"when (?:a |any )?call (?:comes|rings)[,]? (?:say|reply|tell them|tell)[ ]+(.+)",
            r"tell (?:all )?callers[ ]+(.+)",
            r"tell (?:any|every) caller[ ]+(.+)",
            r"say to callers[ ]+(.+)",
            r"reply to (?:all )?calls with[ ]+(.+)",
            r"answer (?:every|all) calls? with[ ]+(.+)",
            r"auto[- ]?reply (?:with|saying)[ ]+(.+)",
            r"auto[- ]?reply[ ]*[:=][ ]*(.+)",
        )
        for pattern in patterns:
            match = re.search(pattern, text, re.IGNORECASE)
            if match:
                message = match.group(1).strip().strip('"\'').strip()
                if message:
                    return message
        return None

    @staticmethod
    def _extract_bulk_rule(text: str) -> tuple[str, str] | None:
        """'if Mom calls say X' / 'if the boss calls tell them Y'."""
        match = re.search(
            r"if\s+(?:my\s+)?(.+?)\s+calls?[,]?\s+(?:say|tell them|reply|tell)\s+(.+)",
            text, re.IGNORECASE)
        if not match:
            return None
        who = match.group(1).strip().strip('"\'').strip()
        message = match.group(2).strip().strip('"\'').strip()
        if not who or not message:
            return None
        return who, message


command_router = CommandRouter()
