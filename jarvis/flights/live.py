"""
jarvis/flights/live.py — the live aircraft layer behind the Cesium globe.

WHAT THIS IS
    A poller that reads the authenticated OpenSky feed through the project's
    existing `core.features.flight.opensky` client and turns it into compact,
    globe-ready records: position, altitude, heading, speed, vertical rate, a
    short trail, and a *derived* indication of climb/descent.

WHY IT DOES NOT INVENT A SCHEDULE
    OpenSky publishes **state vectors**: where an aircraft is, how fast, in which
    direction, and its transponder hex. It does NOT publish airline schedules,
    gates, terminals, origin, or destination. Those come from airline/airport
    systems that OpenSky is not connected to.

    A callsign is often the flight number (e.g. "THY1"), and people naturally
    read that as "this is Turkish Airlines flight TK1", which is a reasonable
    guess and NOT a fact about this particular aircraft's route. So:

      * `callsign` is reported exactly as received, with a note that it is an
        identifier, not a route;
      * `airline` is left None unless a callsign-prefix table (offline, in this
        file) matches — and even then it is labelled a *likely* operator;
      * `origin`, `destination`, `gate`, `terminal` are **never set**. They are
        absent from the payload entirely, so the UI cannot show a blank field
        that looks like missing data instead of a category that does not exist.

    This is enforced by a test, not just a comment: see
    `tests/test_flights.py::ScheduleHonestyTests`.

COST
    One HTTP request per POLL_SECONDS (authenticated tier allows far more than
    this). The registered callback updates the globe; nothing here touches Qt.
"""
from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Optional

# How often to refresh while the globe is visible. OpenSky's authenticated
# tier permits roughly one request per 5 s; 12 s is polite, still feels live,
# and leaves headroom for the user's other lookups.
POLL_SECONDS = 12.0

# A trail is the last few positions, drawn as a fading line so direction of
# travel is obvious without an arrow. Ten samples ≈ two minutes of flight.
TRAIL_POINTS = 10

# Above this many aircraft the globe would draw thousands of entities and drop
# frames on this machine's integrated GPU. The feed is thinned by altitude so
# the busiest airspace is sampled evenly rather than truncated by list order
# (which would delete every aircraft in the eastern hemisphere).
MAX_AIRCRAFT = 900

# Callsign prefixes that identify an operator with high confidence. Used ONLY
# to label the operator as "likely" — never to claim a route. Kept short and
# obvious; a wrong guess is worse than no guess, so entries here are IATA/ICAO
# prefixes that are stable and unambiguous.
_AIRLINE_PREFIXES: tuple[tuple[str, str], ...] = (
    ("THY", "Turkish Airlines"), ("PGT", "Pegasus"), ("SWR", "Swiss"),
    ("BAW", "British Airways"), ("EZY", "easyJet"), ("DLH", "Lufthansa"),
    ("AFR", "Air France"), ("KLM", "KLM"), ("UAE", "Emirates"),
    ("QTR", "Qatar Airways"), ("SVA", "Saudia"), ("AAL", "American Airlines"),
    ("DAL", "Delta"), ("UAL", "United"), ("SWA", "Southwest"),
    ("RYR", "Ryanair"), ("WZZ", "Wizz Air"), ("IBE", "Iberia"),
    ("ITY", "ITA Airways"), ("SAS", "SAS"), ("FIN", "Finnair"),
    ("AUA", "Austrian"), ("TAP", "TAP Air Portugal"), ("SIA", "Singapore Airlines"),
    ("CPA", "Cathay Pacific"), ("ANA", "All Nippon Airways"), ("JAL", "Japan Airlines"),
    ("KAL", "Korean Air"), ("AAR", "Asiana"), ("CCA", "Air China"),
    ("CSN", "China Southern"), ("CES", "China Eastern"), ("EFD", "Emirates SkyCargo"),
)


def likely_operator(callsign: str) -> Optional[str]:
    """A best-effort operator name from the callsign prefix, or None.

    Prefixed with 'likely' everywhere it is shown, because the callsign is the
    only evidence available and a reassigned or ferry callsign will not match.
    """
    text = str(callsign or "").strip().upper()
    if len(text) < 3:
        return None
    prefix = text[:3]
    for code, name in _AIRLINE_PREFIXES:
        if prefix == code:
            return name
    return None


def vertical_phase(vertical_rate_ms: Optional[float]) -> str:
    """'climbing' / 'descending' / 'level' / 'unknown' from the vertical rate.

    Thresholds are in m/s: a real climb is sustained, and ±1 m/s would label
    the jitter of level flight as a climb. 2 m/s ≈ 400 ft/min.
    """
    if vertical_rate_ms is None:
        return "unknown"
    rate = float(vertical_rate_ms)
    if rate > 2.0:
        return "climbing"
    if rate < -2.0:
        return "descending"
    return "level"


@dataclass
class AircraftRecord:
    """One aircraft, as the globe needs it. Absent data is None, never 0."""

    icao24: str
    callsign: str
    latitude: float
    longitude: float
    altitude_m: Optional[float]
    velocity_ms: Optional[float]
    heading: Optional[float]
    vertical_rate_ms: Optional[float]
    on_ground: bool
    country: str
    trail: list = field(default_factory=list[list[float]])

    def to_globe(self) -> dict:
        """The JSON-safe shape the Cesium layer consumes.

        Deliberately no origin/destination/gate/terminal keys: see the module
        docstring. A consumer that wants them cannot silently get a blank.
        """
        operator = likely_operator(self.callsign)
        return {
            "id": self.icao24,
            "callsign": self.callsign or self.icao24,
            "country": self.country,
            "lat": round(self.latitude, 5),
            "lon": round(self.longitude, 5),
            "alt_m": None if self.altitude_m is None else round(self.altitude_m),
            "alt_ft": None if self.altitude_m is None else round(self.altitude_m * 3.28084),
            "speed_kn": None if self.velocity_ms is None else round(self.velocity_ms * 1.94384),
            "heading": None if self.heading is None else round(self.heading),
            "phase": vertical_phase(self.vertical_rate_ms),
            "on_ground": self.on_ground,
            "operator": operator,
            "operator_is_guess": operator is not None,
            "trail": [[round(lat, 4), round(lon, 4)] for lat, lon in self.trail[-TRAIL_POINTS:]],
        }


def _thin(records: list[AircraftRecord], limit: int = MAX_AIRCRAFT) -> list[AircraftRecord]:
    """Sample down to `limit` evenly ACROSS THE GLOBE, not by list order.

    Truncating the feed kept whatever OpenSky listed first, which is arbitrary
    and, in practice, emptied whole regions. Sorting by position and taking a
    regular stride keeps the distribution honest at every zoom level.
    """
    if len(records) <= limit:
        return records
    ordered = sorted(records, key=lambda r: (r.latitude, r.longitude))
    stride = len(ordered) / float(limit)
    return [ordered[int(index * stride)] for index in range(limit)]


class FlightFeed:
    """Polls OpenSky on a daemon thread and calls back with globe-ready data.

    Lifecycle: `start()` / `stop()`. Safe to call either twice. The callback is
    invoked from the poller thread, so the receiver (the HUD) must marshal onto
    its own UI thread — `ui.py` does that through a Qt signal.
    """

    def __init__(self, on_update: Optional[Callable[[dict], None]] = None,
                 interval: float = POLL_SECONDS) -> None:
        self._callback = on_update
        self._interval = max(5.0, float(interval))
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._trails: dict[str, list[list[float]]] = {}
        self._lock = threading.Lock()
        self._last: dict = {"aircraft": [], "count": 0, "updated_at": None, "error": None}
        self._last_error: Optional[str] = None
        self._last_ok: float = 0.0

    # ── Lifecycle ───────────────────────────────────────────────────────
    def start(self) -> bool:
        """Begin polling. Returns False if already running."""
        if self._thread is not None and self._thread.is_alive():
            return False
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="jarvis-flight-feed",
                                        daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    # ── Polling ─────────────────────────────────────────────────────────
    def _run(self) -> None:
        # First fetch immediately so the globe is populated on open rather than
        # after one whole interval.
        while not self._stop.is_set():
            try:
                self.poll_once()
            except Exception as exc:              # never let the thread die
                self._last_error = f"{type(exc).__name__}: {exc}"
                self._emit_error(self._last_error)
            self._stop.wait(self._interval)

    def poll_once(self) -> dict:
        """One fetch + transform. Public so tests can drive it directly."""
        from core.features.flight import opensky

        try:
            states = opensky.fetch_states(use_cache=False)
        except opensky.OpenSkyError as exc:
            self._last_error = str(exc)
            self._emit_error(self._last_error)
            raise
        except Exception as exc:                  # noqa: BLE001 - reported upward
            self._last_error = f"{type(exc).__name__}: {exc}"
            self._emit_error(self._last_error)
            raise

        records: list[AircraftRecord] = []
        seen: set[str] = set()
        for state in states:
            if not state.has_position():
                continue
            lat, lon = float(state.latitude), float(state.longitude)
            if not (math.isfinite(lat) and math.isfinite(lon)):
                continue
            key = state.icao24 or f"{lat:.3f},{lon:.3f}"
            if key in seen:
                continue
            seen.add(key)

            with self._lock:
                trail = self._trails.setdefault(key, [])
                if not trail or trail[-1] != [round(lat, 4), round(lon, 4)]:
                    trail.append([round(lat, 4), round(lon, 4)])
                    del trail[:-TRAIL_POINTS]

            records.append(AircraftRecord(
                icao24=state.icao24,
                callsign=state.callsign,
                latitude=lat,
                longitude=lon,
                altitude_m=state.geo_altitude_m if state.geo_altitude_m is not None else state.altitude_m,
                velocity_ms=state.velocity_ms,
                heading=state.heading,
                vertical_rate_ms=state.vertical_rate_ms,
                on_ground=state.on_ground,
                country=state.country,
                trail=list(trail),
            ))

        # Drop trails for aircraft that have left the feed, so the map does not
        # grow without bound over a long session.
        with self._lock:
            for key in [k for k in self._trails if k not in seen]:
                self._trails.pop(key, None)

        thinned = _thin(records)
        payload = {
            "aircraft": [record.to_globe() for record in thinned],
            "count": len(thinned),
            "total_seen": len(records),
            "updated_at": time.time(),
            "error": None,
            "caption": self.caption(),
        }
        self._last = payload
        self._last_error = None
        self._last_ok = time.time()
        if self._callback is not None:
            try:
                self._callback(payload)
            except Exception:
                pass
        return payload

    def _emit_error(self, message: str) -> None:
        """Tell the UI the feed failed, keeping the last good data visible."""
        payload = dict(self._last)
        payload["error"] = message
        payload["caption"] = self.caption()
        if self._callback is not None:
            try:
                self._callback(payload)
            except Exception:
                pass

    # ── Status ──────────────────────────────────────────────────────────
    def snapshot(self) -> dict:
        """Last payload without waiting for the network."""
        data = dict(self._last)
        data["running"] = self.running
        data["error"] = self._last_error
        data["caption"] = self.caption()
        return data

    def caption(self) -> str:
        """The one line the globe shows about what this data IS.

        Wording is deliberate, and a test asserts it: the failure mode here is a
        panel that looks like a flight-status board while carrying none of the
        information a status board has.
        """
        return ("Live positions from OpenSky state vectors. Callsign is an "
                "aircraft identifier, not a route — schedules, gates and "
                "destinations are not available from this source.")

    # ── In-memory helpers (tests) ───────────────────────────────────────
    def reset(self) -> None:
        with self._lock:
            self._trails.clear()
        self._last = {"aircraft": [], "count": 0, "updated_at": None, "error": None}
        self._last_error = None
