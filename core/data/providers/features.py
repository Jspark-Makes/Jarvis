# Publishes the Calls and Games panels to the HUD.

#Discovery is expensive (registry reads, --content), so the games list is built
#once and then reused; the provider only re-scans when explicitly asked.
#"
from __future__ import annotations
import logging
from core.data.providers.base import BaseProvider
from core.features.call_manager import call_manager
from core.features.game_launcher import game_launcher

log = logging.getLogger(__name__)


class FeaturesProvider(BaseProvider):
    topic = "features.snapshot"
    interval_sec = 10.0

    def __init__(self, bus=None) -> None:
        super().__init__(bus)
        self._games: list = []
        self._scanned = False

    def rescan(self) -> None:
        self._scanned = False
        self._safe_tick()

    def fetch(self) -> dict:
        rule = call_manager.rule
        if not self._scanned:
            try:
                self._games = game_launcher.games_for_ui()
            except Exception:
                log.exception("Game scan failed")
                self._games = []
            self._scanned = True
        return {
            "calls": {
                "rule": {
                    "mode": rule.mode,
                    "message": rule.message,
                    "whitelist": rule.whitelist,
                    "blacklist": rule.blacklist,
                },
                "contact_rules": rule.contact_rules,
                "backend": call_manager.backend_name(),
                "events": call_manager.recent_events(20),
            },
            "games": {"games": self._games},
        }
