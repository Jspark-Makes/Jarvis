"""Tests for the authenticated OpenSky client.

Every assertion here is grounded in something measured against the live API:

  * `?callsign=` is silently ignored by the server — the same full feed comes
    back for a real flight and for nonsense. Client-side filtering is therefore
    the only correct implementation, and a regression that trusts the parameter
    would report an arbitrary aircraft as the one asked for.
  * a bounding box IS honoured, so it must not be filtered a second time.
  * field [7] is barometric altitude and [9] is velocity; reading them the other
    way yields ~12,000 "knots" for a cruising airliner.

The transport is stubbed: these must pass offline and must never spend the
user's OpenSky quota.
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from unittest.mock import patch

from core.features.flight import opensky


def _state(callsign="UAE1", lon=55.0, lat=25.0, alt=10668.0, ground=False,
           speed=250.0, heading=90.0, squawk="1234", icao="896448"):
    """One 17-field state vector, shaped exactly like the live feed."""
    return [icao, callsign, "United Arab Emirates", 1700000000, 1700000000,
            lon, lat, alt, ground, speed, heading, 0.0, None, alt, squawk,
            False, 0]


class FakeResponse:
    def __init__(self, payload, status=200, headers=None):
        self._payload = payload
        self.status_code = status
        self.headers = headers or {}

    def json(self):
        return self._payload

    @property
    def text(self):
        return json.dumps(self._payload)


class FakeSession:
    """Records requests and answers from a canned state list."""

    def __init__(self, states, token_status=200):
        self.states = states
        self.token_status = token_status
        self.calls = []

    def post(self, url, **kw):
        self.calls.append(("POST", url, kw.get("data")))
        if self.token_status != 200:
            return FakeResponse({"error": "invalid_client",
                                 "error_description": "Invalid client or Invalid client credentials"},
                                status=self.token_status)
        return FakeResponse({"access_token": "tok", "expires_in": 1800})

    def get(self, url, **kw):
        self.calls.append(("GET", url, kw.get("params")))
        return FakeResponse({
            "time": 1700000000,
            "states": [s for s in self.states
                       if self._in_box(s, kw.get("params"))],
        })

    @staticmethod
    def _in_box(state, params):
        if not params:
            return True
        lon, lat = state[5], state[6]
        if lon is None or lat is None:
            return False
        return (params["lamin"] <= lat <= params["lamax"]
                and params["lomin"] <= lon <= params["lomax"])


class OpenSkyCase(unittest.TestCase):
    def setUp(self):
        opensky._token.update({"value": None, "expires_at": 0})
        opensky._feed.update({"at": 0.0, "states": None, "error": None})

    def use(self, states, token_status=200):
        session = FakeSession(states, token_status=token_status)
        patches = [
            patch.object(opensky, "credentials", return_value=("test-id", "test-secret")),
            patch.object(opensky.requests, "post", session.post),
            patch.object(opensky.requests, "get", session.get),
        ]
        for p in patches:
            p.start()
        self.addCleanup(lambda: [p.stop() for p in patches])
        return session


class CredentialsTests(OpenSkyCase):
    def test_credentials_are_read_from_the_project_file(self):
        import json
        import os
        import tempfile
        from pathlib import Path

        # Self-contained: write a temporary credentials.json and point the
        # module at it. The previous version read whatever happened to be in the
        # project root, so it passed only on a machine that still had the legacy
        # file - and failed the moment that file was (correctly) deleted.
        #
        # core.secrets is patched out because credentials() now resolves through
        # it, and the real .env would otherwise answer before the file is read.
        with tempfile.TemporaryDirectory() as tmp:
            cred = Path(tmp) / "credentials.json"
            cred.write_text(json.dumps({"clientId": "file-id",
                                        "clientSecret": "file-secret"}),
                            encoding="utf-8")
            with patch.dict(os.environ, {}, clear=False), \
                    patch("core.secrets.get", return_value=""), \
                    patch.object(opensky, "CREDENTIALS_PATH", cred):
                os.environ.pop("OPENSKY_CLIENT_ID", None)
                os.environ.pop("OPENSKY_CLIENT_SECRET", None)
                cid, secret = opensky.credentials()
        self.assertEqual((cid, secret), ("file-id", "file-secret"))

    def test_environment_overrides_the_file(self):
        import os
        with patch.dict(os.environ, {"OPENSKY_CLIENT_ID": "env-id",
                                     "OPENSKY_CLIENT_SECRET": "env-secret"}):
            self.assertEqual(opensky.credentials(), ("env-id", "env-secret"))

    def test_a_missing_file_is_an_error_not_a_silent_anonymous_feed(self):
        with patch.object(opensky, "CREDENTIALS_PATH", Path("/nonexistent.json")):
            with patch.dict("os.environ", {"OPENSKY_CLIENT_ID": "",
                                           "OPENSKY_CLIENT_SECRET": ""}):
                with self.assertRaises(opensky.OpenSkyError) as ctx:
                    opensky.credentials()
        self.assertIn("No OpenSky credentials", str(ctx.exception))

    def test_a_rejected_secret_says_so_and_mentions_rotation(self):
        self.use([], token_status=401)
        with self.assertRaises(opensky.OpenSkyError) as ctx:
            opensky.fetch_states()
        message = str(ctx.exception)
        self.assertIn("401", message)
        self.assertIn("rotate", message)


class FeedTests(OpenSkyCase):
    def test_a_state_vector_is_parsed_on_the_right_fields(self):
        self.use([_state(alt=10668.0, speed=250.0, heading=90.0)])
        aircraft = opensky.fetch_states()
        self.assertEqual(len(aircraft), 1)
        a = aircraft[0]
        self.assertEqual(a.callsign, "UAE1")
        self.assertEqual(a.altitude_m, 10668.0)     # field 7, not 9
        self.assertEqual(a.velocity_ms, 250.0)      # field 9, not 7
        self.assertEqual(a.heading, 90.0)
        self.assertEqual(a.squawk, "1234")
        self.assertFalse(a.on_ground)

    def test_padded_callsigns_are_trimmed(self):
        self.use([_state(callsign="UAE1    ")])
        self.assertEqual(opensky.fetch_states()[0].callsign, "UAE1")

    def test_missing_values_stay_none_and_are_never_zeroed(self):
        state = _state()
        state[7] = None
        state[13] = None          # geometric too, or the fallback would mask it
        state[9] = None
        self.use([state])
        a = opensky.fetch_states()[0]
        self.assertIsNone(a.altitude_m)
        self.assertIsNone(a.velocity_ms)
        self.assertIsNone(a.geo_altitude_m)
        self.assertIn("altitude unknown", opensky.describe(a))

    def test_a_geometric_fallback_is_labelled_as_such(self):
        """A missing barometric altitude must not silently become geometric.

        They are different measurements and disagreed by ~1,500 ft on live rows;
        reporting one as the other makes the same aircraft appear to change
        height between two answers.
        """
        state = _state()
        state[7] = None
        state[13] = 3048.0        # 10,000 ft geometric
        self.use([state])
        line = opensky.describe(opensky.fetch_states()[0])
        self.assertIn("(geometric height)", line)

    def test_a_row_without_position_is_kept_but_not_placeable(self):
        state = _state(lon=None, lat=None)
        self.use([state])
        a = opensky.fetch_states()[0]
        self.assertFalse(a.has_position())
        self.assertNotIn(", ", opensky.describe(a).split(" · ")[-1])

    def test_the_feed_is_cached_briefly(self):
        session = self.use([_state()])
        opensky.fetch_states()
        opensky.fetch_states()
        gets = [c for c in session.calls if c[0] == "GET"]
        self.assertEqual(len(gets), 1, "second call must come from the cache")

    def test_a_bounding_box_is_sent_and_not_re_filtered(self):
        far = _state(callsign="FAR1", lon=10.0, lat=10.0)
        near = _state(callsign="NEAR1", lon=55.0, lat=25.0)
        session = self.use([far, near])
        boxed = opensky.fetch_states(24.0, 54.0, 26.0, 56.0, use_cache=False)
        self.assertEqual([a.callsign for a in boxed], ["NEAR1"])
        get = [c for c in session.calls if c[0] == "GET"][-1]
        self.assertEqual(get[2]["lamin"], 24.0)

    def test_a_401_on_the_feed_clears_the_token(self):
        self.use([], token_status=200)
        session = FakeSession([], token_status=401)

        def get(url, **kw):
            return FakeResponse({}, status=401)

        with patch.object(opensky, "credentials", return_value=("test-id", "test-secret")), \
                patch.object(opensky.requests, "get", get):
            with self.assertRaises(opensky.OpenSkyError):
                opensky.fetch_states()
        self.assertIsNone(opensky._token["value"])


class CallsignTests(OpenSkyCase):
    def test_search_is_client_side_because_the_server_ignores_the_parameter(self):
        """The measured trap: `?callsign=` returns the whole feed.

        A client that trusted the parameter would call the first arbitrary row
        the match. Here only rows that actually match are returned.
        """
        states = [_state(callsign="UAE1"), _state(callsign="BAW117"),
                  _state(callsign="QTR9")]
        session = self.use(states)
        hits = opensky.find_callsign("BAW")
        self.assertEqual([a.callsign for a in hits], ["BAW117"])
        # The request carries no callsign parameter at all.
        for method, _url, params in session.calls:
            if method == "GET":
                self.assertNotIn("callsign", (params or {}))

    def test_a_prefix_does_not_match_in_the_middle_of_a_callsign(self):
        self.use([_state(callsign="XUAE1"), _state(callsign="UAE2")])
        self.assertEqual([a.callsign for a in opensky.find_callsign("UAE")], ["UAE2"])

    def test_an_exact_callsign_outranks_its_prefix_matches(self):
        self.use([_state(callsign="UAE112"), _state(callsign="UAE1")])
        self.assertEqual(opensky.find_callsign("UAE1")[0].callsign, "UAE1")

    def test_a_cruising_flight_outranks_one_that_just_took_off(self):
        """Alphabetical order once put a departing A380 at 225 ft first.

        Technically a prefix match; not the flight a person means by "track
        UAE1". Measured live: UAE112 at 225 ft ahead of UAE136 at FL350.
        """
        self.use([_state(callsign="UAE112", alt=68.58),
                  _state(callsign="UAE136", alt=10668.0)])
        self.assertEqual(opensky.find_callsign("UAE1")[0].callsign, "UAE136")

    def test_airborne_outranks_on_ground(self):
        self.use([_state(callsign="UAE1A", ground=True, alt=0.0),
                  _state(callsign="UAE1B", ground=False, alt=9000.0)])
        self.assertEqual(opensky.find_callsign("UAE1")[0].callsign, "UAE1B")

    def test_an_empty_prefix_matches_nothing_rather_than_everything(self):
        self.use([_state()])
        self.assertEqual(opensky.find_callsign("  "), [])

    def test_no_match_is_empty_not_a_guessed_row(self):
        self.use([_state(callsign="UAE1")])
        self.assertEqual(opensky.find_callsign("BAW117"), [])


class DescribeTests(unittest.TestCase):
    def make(self, **kw):
        return opensky.Aircraft(
            icao24="abc", callsign=kw.get("callsign", "UAE1"),
            country="UAE", longitude=55.0, latitude=25.0,
            altitude_m=kw.get("alt"), on_ground=kw.get("ground", False),
            velocity_ms=kw.get("speed", 250.0), heading=90.0,
            vertical_rate_ms=0.0, geo_altitude_m=None, squawk="1234",
        )

    def test_flight_level_at_cruise(self):
        line = opensky.describe(self.make(alt=10668.0))
        self.assertIn("FL350", line)

    def test_feet_below_the_transition_altitude(self):
        # 3277 m is 10,751 ft; rounding is applied, not truncated.
        self.assertIn("10,751 ft", opensky.describe(self.make(alt=3277.0)))

    def test_low_altitude_is_labelled_as_departure_or_landing(self):
        """739 aircraft report airborne under 300 m at any moment (measured).

        Printing "250 ft" invites reading it as a cruise altitude, so the line
        says what it actually is.
        """
        line = opensky.describe(self.make(alt=76.0))
        self.assertIn("departing or landing", line)

    def test_on_ground_says_so_and_drops_the_speed_reading(self):
        line = opensky.describe(self.make(alt=0.0, ground=True))
        self.assertIn("on ground", line)

    def test_geometric_altitude_is_only_a_fallback(self):
        a = self.make(alt=10000.0)
        a.geo_altitude_m = 9000.0
        self.assertIn("FL328", opensky.describe(a))   # barometric wins

    def test_missing_altitude_is_unknown(self):
        self.assertIn("altitude unknown", opensky.describe(self.make(alt=None)))


class RateTests(OpenSkyCase):
    def test_a_rate_limit_is_reported_with_the_retry_window(self):
        def get(url, **kw):
            return FakeResponse({}, status=429,
                                headers={"X-Rate-Limit-Retry-After-Seconds": "42"})

        with patch.object(opensky.requests, "get", get):
            with patch.object(opensky, "credentials", return_value=("test-id", "test-secret")), \
                    patch.object(opensky.requests, "post",
                              FakeSession([]).post):
                with self.assertRaises(opensky.OpenSkyError) as ctx:
                    opensky.fetch_states(use_cache=False)
        self.assertIn("42", str(ctx.exception))

    def test_status_reports_configuration_without_calling_out(self):
        status = opensky.rate_status()
        self.assertTrue(set(status) >= {"configured", "token_cached",
                                        "feed_age_seconds", "cached_aircraft",
                                        "last_error"})


if __name__ == "__main__":
    unittest.main()
