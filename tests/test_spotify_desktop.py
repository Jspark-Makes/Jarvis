from __future__ import annotations

import unittest
from unittest.mock import patch

from core.features import spotify, vynex


class SpotifyDesktopTests(unittest.TestCase):
    def test_play_search_opens_spotify_search_without_claiming_playback(self):
        with patch.object(spotify, "_open", return_value={"ok": True, "message": "Opened Spotify."}) as opened:
            result = spotify.control("play", query="Neon Lights")
        opened.assert_called_once_with("spotify:search:Neon%20Lights")
        self.assertEqual(result["message"], "Opened Spotify search. Choose a result in Spotify to start playback.")

    def test_status_never_claims_a_loaded_track(self):
        with patch.object(spotify, "_spotify_running", return_value=True):
            result = spotify.status()
        self.assertTrue(result["connected"])
        self.assertFalse(result["hasTrack"])
        self.assertEqual(result["playbackState"], "unknown")

    def test_media_keys_are_not_sent_when_spotify_is_closed(self):
        with patch.object(spotify.sys, "platform", "win32"), \
                patch.object(spotify, "_spotify_running", return_value=False):
            result = spotify.control("next")
        self.assertFalse(result["ok"])
        self.assertIn("no media command was sent", result["error"])

    def test_selected_player_routes_manual_music_commands_to_spotify(self):
        with patch.object(vynex, "selected_player", return_value="spotify"), \
                patch("core.features.spotify.route_command", return_value="Spotify command.") as route:
            result = vynex.route_command("pause the music")
        route.assert_called_once_with("pause the music")
        self.assertEqual(result, "Spotify command.")


if __name__ == "__main__":
    unittest.main()
