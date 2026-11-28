"""Tests for jarvis/flights/live.py — the aircraft layer behind the globe.

The important ones are in `ScheduleHonestyTests`. A tracker that renders a
plausible-looking destination is worse than one that renders nothing: the user
has no way to tell the invention from the truth.
"""
from __future__ import annotations

import unittest
from dataclasses import dataclass
from types import SimpleNamespace
from unittest.mock import patch

from jarvis.flights import live


@dataclass
class FakeState:
    """Stands in for core.features.flight.opensky.Aircraft."""

    icao24: str = "4b1814"
    callsign: str = "SWR123"
    country: str = "Switzerland"
    longitude: float | None = 8.5
    latitude: float | None = 47.4
    altitude_m: float | None = 10000.0
    on_ground: bool = False
    velocity_ms: float | None = 230.0
    heading: float | None = 90.0
    vertical_rate_ms: float | None = 0.0
    geo_altitude_m: float | None = 10300.0
    squawk: str | None = "1000"

    def has_position(self) -> bool:
        return self.longitude is not None and self.latitude is not None


def _patch_feed(states):
    return patch("core.features.flight.opensky.fetch_states", return_value=states)


class TransformTests(unittest.TestCase):
    def setUp(self):
        self.feed = live.FlightFeed(interval=60)
        self.addCleanup(self.feed.reset)

    def test_altitude_prefers_geometric_when_present(self):
        with _patch_feed([FakeState()]):
            payload = self.feed.poll_once()
        record = payload["aircraft"][0]
        self.assertEqual(record["alt_m"], 10300)

    def test_speed_is_reported_in_knots_and_metres(self):
        with _patch_feed([FakeState(velocity_ms=100.0)]):
            record = self.feed.poll_once()["aircraft"][0]
        self.assertEqual(record["speed_kn"], 194)          # 100 m/s ≈ 194 kt
        self.assertEqual(record["alt_ft"], 33793)

    def test_missing_values_stay_null_not_zero(self):
        with _patch_feed([FakeState(altitude_m=None, geo_altitude_m=None,
                                    velocity_ms=None, heading=None)]):
            record = self.feed.poll_once()["aircraft"][0]
        # None means "the feed did not report it". A 0 would read as sea level
        # and a 0-knot aircraft on the globe, which is a different claim.
        self.assertIsNone(record["alt_m"])
        self.assertIsNone(record["speed_kn"])
        self.assertIsNone(record["heading"])
        self.assertEqual(record["phase"], "level")

    def test_aircraft_without_a_position_is_skipped(self):
        with _patch_feed([FakeState(longitude=None, latitude=None), FakeState(icao24="abc123")]):
            payload = self.feed.poll_once()
        self.assertEqual(payload["count"], 1)
        self.assertEqual(payload["aircraft"][0]["id"], "abc123")

    def test_non_finite_coordinates_are_skipped(self):
        with _patch_feed([FakeState(latitude=float("nan")), FakeState(icao24="ok1")]):
            payload = self.feed.poll_once()
        self.assertEqual(payload["count"], 1)

    def test_trail_grows_and_is_capped(self):
        for step in range(20):
            with _patch_feed([FakeState(latitude=47.0 + step * 0.01)]):
                self.feed.poll_once()
        record = self.feed.poll_once.__self__  # noqa: F841 - readability only
        with _patch_feed([FakeState(latitude=48.0)]):
            payload = self.feed.poll_once()
        trail = payload["aircraft"][0]["trail"]
        self.assertLessEqual(len(trail), live.TRAIL_POINTS)

    def test_trail_is_forgotten_when_the_aircraft_leaves(self):
        with _patch_feed([FakeState()]):
            self.feed.poll_once()
        self.assertIn("4b1814", self.feed._trails)
        with _patch_feed([FakeState(icao24="different")]):
            self.feed.poll_once()
        self.assertNotIn("4b1814", self.feed._trails)

    def test_thinning_samples_across_the_globe_not_by_list_order(self):
        states = [FakeState(icao24=f"a{i:04d}", latitude=-80 + i * 0.16) for i in range(2000)]
        thinned = live._thin(states, limit=100)
        self.assertEqual(len(thinned), 100)
        # A stride sample must span the full range; truncation would keep only
        # the southernmost aircraft, which is the bug this guards.
        latitudes = [s.latitude for s in thinned]
        self.assertLess(min(latitudes), -70)
        self.assertGreater(max(latitudes), 60)

    def test_payload_is_json_safe(self):
        import json
        with _patch_feed([FakeState()]):
            json.dumps(self.feed.poll_once())


class PhaseTests(unittest.TestCase):
    def test_climb_and_descent_need_a_sustained_rate(self):
        self.assertEqual(live.vertical_phase(5.0), "climbing")
        self.assertEqual(live.vertical_phase(-5.0), "descending")
        self.assertEqual(live.vertical_phase(0.5), "level")       # jitter
        self.assertEqual(live.vertical_phase(None), "unknown")


class OperatorTests(unittest.TestCase):
    def test_known_prefix_is_recognised(self):
        self.assertEqual(live.likely_operator("SWR123"), "Swiss")

    def test_unknown_prefix_returns_none_rather_than_guessing(self):
        self.assertIsNone(live.likely_operator("ZZZ999"))
        self.assertIsNone(live.likely_operator(""))

    def test_operator_is_flagged_as_a_guess(self):
        feed = live.FlightFeed(interval=60)
        with _patch_feed([FakeState(callsign="SWR123")]):
            record = feed.poll_once()["aircraft"][0]
        self.assertEqual(record["operator"], "Swiss")
        self.assertTrue(record["operator_is_guess"])


class ScheduleHonestyTests(unittest.TestCase):
    """The product requirement, as an executable check.

    OpenSky state vectors carry no schedule. If a future change starts
    populating these fields from somewhere, this fails and forces the decision
    to be made deliberately rather than by accident.
    """

    FORBIDDEN = ("origin", "destination", "arrival", "departure", "gate",
                 "terminal", "route", "eta", "scheduled", "delay")

    def _record(self):
        feed = live.FlightFeed(interval=60)
        with _patch_feed([FakeState()]):
            return feed.poll_once()["aircraft"][0]

    def test_record_has_no_schedule_fields(self):
        record = self._record()
        for key in record:
            for banned in self.FORBIDDEN:
                self.assertNotIn(banned, key.lower(),
                                 f"'{key}' looks like schedule data OpenSky does not provide")

    def test_caption_states_the_limitation(self):
        caption = live.FlightFeed().caption().lower()
        self.assertIn("not available", caption)
        self.assertIn("schedule", caption)
        self.assertIn("gate", caption)
        self.assertIn("state vector", caption)

    def test_source_is_named(self):
        self.assertIn("opensky", live.FlightFeed().caption().lower())


class ErrorHandlingTests(unittest.TestCase):
    def test_a_feed_error_is_reported_and_keeps_last_good_data(self):
        feed = live.FlightFeed(interval=60)
        with _patch_feed([FakeState()]):
            feed.poll_once()

        from core.features.flight.opensky import OpenSkyError
        with patch("core.features.flight.opensky.fetch_states",
                   side_effect=OpenSkyError("rate limited")):
            with self.assertRaises(OpenSkyError):
                feed.poll_once()

        snap = feed.snapshot()
        self.assertIn("rate limited", snap["error"])
        self.assertEqual(snap["count"], 1, "the last good aircraft list must stay visible")

    def test_callback_receives_the_payload(self):
        received = []
        feed = live.FlightFeed(on_update=received.append, interval=60)
        with _patch_feed([FakeState()]):
            feed.poll_once()
        self.assertEqual(len(received), 1)
        self.assertEqual(received[0]["count"], 1)

    def test_a_failing_callback_does_not_break_the_poll(self):
        def boom(_payload):
            raise RuntimeError("ui died")
        feed = live.FlightFeed(on_update=boom, interval=60)
        with _patch_feed([FakeState()]):
            payload = feed.poll_once()
        self.assertEqual(payload["count"], 1)


if __name__ == "__main__":
    unittest.main()
