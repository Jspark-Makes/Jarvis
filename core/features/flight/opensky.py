"""Authenticated OpenSky client for JARVIS.

WHY THIS EXISTS ALONGSIDE actions/web_search.py

    The project's existing flight lookup uses adsb.fi, which needs no key and
    works well for "what is overhead". It has one real limit: it answers per
    area, so a single aircraft by callsign means pulling a radius around a point
    and hoping the plane is inside it. OpenSky, with the client credentials now
    configured, gives the AUTHENTICATED global feed: the whole planet in one
    request, so any callsign can be found regardless of where it is.

WHAT WAS MEASURED, NOT ASSUMED

    1. The `?callsign=` query parameter is SILENTLY IGNORED. Asking for "UAE1",
       "BAW117" and "NOPE99" each returned the full ~12,500-aircraft feed, in a
       different order each time. A naive implementation would have reported the
       first row as the match — inventing a flight. Callsign search here is
       therefore done CLIENT-SIDE, after downloading the feed.
    2. A bounding box (`lamin/lomin/lamax/lomax`) IS honoured: the Istanbul box
       returned 27 rows from the server and 27 when filtered locally.
    3. The 17-field state vector, verified on a live row:
         [0] icao24        [1] callsign (padded)   [2] origin_country
         [3] time_position [4] last_contact        [5] longitude
         [6] latitude      [7] BARO ALTITUDE (m)   [8] on_ground
         [9] VELOCITY (m/s)[10] true_track (deg)   [11] vertical_rate (m/s)
         [12] sensors      [13] geo_altitude (m)   [14] squawk
         [15] spi          [16] position_source
       Field 7 is altitude, not speed; reading it as speed yields ~12,000 knots.

HONESTY RULES

    - A missing field is reported as missing, never filled with a plausible
      value. `None` altitude is "unknown", not "0 m".
    - If the feed fails, the caller is told it failed. There is no cached
      fallback here that could present a stale position as current without
      saying so.
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import requests

BASE_DIR = Path(__file__).resolve().parents[3]
CREDENTIALS_PATH = BASE_DIR / "credentials.json"

TOKEN_URL = ("https://auth.opensky-network.org/auth/realms/opensky-network/"
             "protocol/openid-connect/token")
STATES_URL = "https://opensky-network.org/api/states/all"

# A whole-world snapshot is large. Cached briefly so a burst of questions
# ("what is overhead", then "where is UAE1") does not re-download 12,500 rows;
# short enough that a position is never stale by more than a minute.
FEED_TTL_SECONDS = 45
TOKEN_REFRESH_MARGIN = 120

_lock = threading.Lock()
_token: dict = {"value": None, "expires_at": 0.0}
_feed: dict = {"at": 0.0, "states": None, "error": None}


class OpenSkyError(RuntimeError):
    """Any reason the live feed could not be read. Never swallowed silently."""


def credentials() -> tuple[str, str]:
    """The OpenSky client id/secret, from .env / the environment / credentials.json.

    Raised as an error when absent rather than returning empties: a client that
    silently runs unauthenticated would look like it works while receiving the
    heavily-throttled anonymous feed.

    WHY THIS GOES THROUGH core.secrets
    ----------------------------------
    This used to read os.environ directly, which is EMPTY under pythonw.exe
    unless something has loaded `.env` first. The app starts that way, so the
    lookup silently fell through to `credentials.json` - a file left over from
    the older setup, holding a placeholder client id. OpenSky then answered 401
    "Invalid client" on every poll and the flight map stayed empty, even though
    the real credentials in `.env` were valid (verified: the same pair mints a
    token when read from .env). core.secrets implements the project's one
    precedence rule and loads `.env` itself.

    A value that still looks like a placeholder is rejected rather than sent,
    so a leftover file cannot masquerade as configured again.
    """
    import os

    cid = secret = ""
    try:
        from core.secrets import get as _secret
        cid = (_secret("opensky_client_id") or "").strip()
        secret = (_secret("opensky_client_secret") or "").strip()
    except Exception:
        pass
    if not (cid and secret):
        cid = (os.environ.get("OPENSKY_CLIENT_ID") or "").strip()
        secret = (os.environ.get("OPENSKY_CLIENT_SECRET") or "").strip()
    if cid and secret:
        return cid, secret
    try:
        data = json.loads(CREDENTIALS_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise OpenSkyError(
            f"No OpenSky credentials. Put clientId/clientSecret in "
            f"{CREDENTIALS_PATH} or set OPENSKY_CLIENT_ID / OPENSKY_CLIENT_SECRET."
        )
    except (OSError, json.JSONDecodeError) as exc:
        raise OpenSkyError(f"credentials.json is unreadable: {exc}") from exc

    cid = str(data.get("clientId") or "").strip()
    secret = str(data.get("clientSecret") or "").strip()
    if not cid or not secret:
        raise OpenSkyError("credentials.json is missing clientId or clientSecret.")
    # credentials.json is the LEGACY location. If it still holds the example
    # placeholder, saying so is far more useful than letting OpenSky answer
    # with an opaque "Invalid client".
    if "your-client" in cid.lower() or cid.lower() in {"client-id", "clientid"}:
        raise OpenSkyError(
            "credentials.json still contains the example placeholder. Set "
            "OPENSKY_CLIENT_ID / OPENSKY_CLIENT_SECRET in .env instead "
            "(https://opensky-network.org/ -> Account -> API client).")
    return cid, secret


def configured() -> bool:
    try:
        credentials()
        return True
    except OpenSkyError:
        return False


def _access_token() -> str:
    """An OAuth2 client-credentials token, reused until shortly before expiry."""
    with _lock:
        if _token["value"] and time.time() < _token["expires_at"] - TOKEN_REFRESH_MARGIN:
            return _token["value"]

    cid, secret = credentials()
    try:
        response = requests.post(
            TOKEN_URL,
            data={
                "grant_type": "client_credentials",
                "client_id": cid,
                "client_secret": secret,
            },
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            timeout=25,
        )
    except requests.RequestException as exc:
        raise OpenSkyError(f"Could not reach the OpenSky token service: {exc}") from exc

    if response.status_code != 200:
        # 401 here almost always means the client secret was rotated or revoked.
        detail = ""
        try:
            detail = (response.json().get("error_description")
                      or response.json().get("error") or "")
        except Exception:
            detail = (response.text or "")[:200]
        raise OpenSkyError(
            f"OpenSky rejected the credentials ({response.status_code}): "
            f"{detail or 'no detail'}. If the secret was shared publicly, rotate it."
        )

    payload = response.json()
    token = payload.get("access_token")
    if not token:
        raise OpenSkyError("OpenSky returned no access token.")
    with _lock:
        _token["value"] = token
        _token["expires_at"] = time.time() + int(payload.get("expires_in", 1800))
    return token


@dataclass
class Aircraft:
    """One live aircraft. Missing values stay None — never guessed."""

    icao24: str
    callsign: str
    country: str
    longitude: Optional[float]
    latitude: Optional[float]
    altitude_m: Optional[float]
    on_ground: bool
    velocity_ms: Optional[float]
    heading: Optional[float]
    vertical_rate_ms: Optional[float]
    geo_altitude_m: Optional[float]
    squawk: Optional[str]

    def has_position(self) -> bool:
        return self.longitude is not None and self.latitude is not None

    def to_dict(self) -> dict:
        return {
            "icao24": self.icao24, "callsign": self.callsign, "country": self.country,
            "longitude": self.longitude, "latitude": self.latitude,
            "altitude_m": self.altitude_m, "on_ground": self.on_ground,
            "velocity_ms": self.velocity_ms, "heading": self.heading,
            "vertical_rate_ms": self.vertical_rate_ms,
            "geo_altitude_m": self.geo_altitude_m, "squawk": self.squawk,
        }


def _to_aircraft(state: list) -> Optional[Aircraft]:
    if not isinstance(state, list) or len(state) < 15:
        return None
    def num(i):
        try:
            return float(state[i]) if state[i] is not None else None
        except (TypeError, ValueError):
            return None
    return Aircraft(
        icao24=str(state[0] or "").strip(),
        callsign=str(state[1] or "").strip(),
        country=str(state[2] or "").strip() or "Unknown",
        longitude=num(5),
        latitude=num(6),
        altitude_m=num(7),
        on_ground=bool(state[8]),
        velocity_ms=num(9),
        heading=num(10),
        vertical_rate_ms=num(11),
        geo_altitude_m=num(13),
        squawk=(str(state[14]).strip() if state[14] is not None else None),
    )


def fetch_states(lamin: Optional[float] = None, lomin: Optional[float] = None,
                 lamax: Optional[float] = None, lomax: Optional[float] = None,
                 use_cache: bool = True) -> list[Aircraft]:
    """The live feed, optionally limited to a bounding box the server honours.

    A bounding-box request is NOT cached: it is one small query, and caching it
    would serve a stale list for a location the user is asking about right now.
    """
    boxed = None not in (lamin, lomin, lamax, lomax)

    if not boxed and use_cache:
        with _lock:
            age = time.time() - _feed["at"]
            if _feed["states"] is not None and age < FEED_TTL_SECONDS:
                return list(_feed["states"])

    token = _access_token()
    params = {}
    if boxed:
        params = {"lamin": lamin, "lomin": lomin, "lamax": lamax, "lomax": lomax}

    try:
        response = requests.get(
            STATES_URL,
            headers={"Authorization": f"Bearer {token}"},
            params=params or None,
            timeout=60,
        )
    except requests.RequestException as exc:
        with _lock:
            _feed["error"] = str(exc)
        raise OpenSkyError(f"Could not reach OpenSky: {exc}") from exc

    if response.status_code == 401:
        # The token was accepted at issue time but refused here: drop it so the
        # next call refreshes instead of retrying the same rejected bearer.
        with _lock:
            _token["value"] = None
        raise OpenSkyError("OpenSky refused the access token (401). "
                           "Credentials may have been revoked.")
    if response.status_code == 429:
        wait = response.headers.get("X-Rate-Limit-Retry-After-Seconds")
        raise OpenSkyError(
            "OpenSky rate limit reached"
            + (f"; retry in {wait}s." if wait else ".") +
            " The authenticated quota resets over time."
        )
    if response.status_code != 200:
        raise OpenSkyError(f"OpenSky returned {response.status_code}: "
                           f"{(response.text or '')[:160]}")

    try:
        payload = response.json()
    except ValueError as exc:
        raise OpenSkyError(f"OpenSky returned malformed JSON: {exc}") from exc

    states = [a for a in (_to_aircraft(s) for s in (payload.get("states") or []))
              if a is not None]

    if not boxed:
        with _lock:
            _feed["at"] = time.time()
            _feed["states"] = states
            _feed["error"] = None
    return states


def find_callsign(prefix: str, limit: int = 5) -> list[Aircraft]:
    """Aircraft whose callsign starts with `prefix`, from the global feed.

    This is client-side on purpose: the server ignores `?callsign=` (measured —
    every prefix returned the full feed), so trusting it would report an
    arbitrary aircraft as the one asked for. `prefix` is matched case-
    insensitively against the PADDED callsign, so "UAE1" finds "UAE1" and
    "UAE123" but not "XUAE1".
    """
    needle = (prefix or "").strip().upper()
    if not needle:
        return []
    hits = [a for a in fetch_states() if a.callsign.upper().startswith(needle)]
    # Ranking, in order of what "track UAE1" most likely means:
    #   1. an EXACT callsign, ahead of any prefix match;
    #   2. the closest prefix ("UAE1" before "UAE168" for the query "UAE1");
    #   3. airborne before on-ground;
    #   4. and among airborne, a CRUISING aircraft before one at 225 ft on
    #      departure. Alphabetical order alone put a just-lifted-off A380 first,
    #      which is technically a match but not the flight the person meant.
    def rank(a: Aircraft) -> tuple:
        alt = a.altitude_m if a.altitude_m is not None else 0.0
        return (a.callsign.upper() != needle,      # exact first
                a.on_ground,                        # airborne first
                alt < 1500.0,                       # cruising before low altitude
                len(a.callsign),                    # shorter = closer to the needle
                a.callsign.upper())

    hits.sort(key=rank)
    return hits[:limit]


def nearest(lat: float, lon: float, limit: int = 5,
            max_nm: float = 250.0) -> list[tuple[Aircraft, float]]:
    """Aircraft nearest a point, with great-circle distance in nautical miles."""
    import math

    def nm(a: Aircraft) -> float:
        if not a.has_position():
            return float("inf")
        r = 3440.065
        p1, p2 = math.radians(lat), math.radians(a.latitude)
        dp = math.radians(a.latitude - lat)
        dl = math.radians(a.longitude - lon)
        h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
        return 2 * r * math.asin(min(1.0, math.sqrt(h)))

    ranked = sorted(((a, nm(a)) for a in fetch_states() if a.has_position()),
                    key=lambda pair: pair[1])
    return [(a, d) for a, d in ranked[:limit] if d <= max_nm]


def describe(a: Aircraft) -> str:
    """One line per aircraft, in the units a controller would read.

    Barometric altitude is used (field 7), falling back to geometric (field 13)
    only when it is absent — they differ, and quietly mixing them would make the
    same aircraft appear to change height between two answers.

    "Airborne under 300 m" is reported as such rather than as a cruising
    altitude: measured on a live feed, 739 aircraft at any moment report
    on_ground=false with a barometric altitude below 300 m (departures and
    arrivals). Calling that "250 ft" invites the reading that the plane is at
    cruise, so low altitude is labelled as the departure/arrival it is.
    """
    parts = [a.callsign or a.icao24]
    # Barometric first, geometric only as an explicitly-marked fallback. The two
    # are different measurements of the same aircraft (they disagreed by ~1,500 ft
    # on the live rows sampled), so presenting a geometric height as if it were
    # the barometric reading would make an aircraft appear to change level between
    # two answers.
    if a.altitude_m is not None:
        altitude, source = a.altitude_m, ""
    elif a.geo_altitude_m is not None:
        altitude, source = a.geo_altitude_m, " (geometric height)"
    else:
        altitude, source = None, ""

    if altitude is not None:
        feet = altitude * 3.28084
        if a.on_ground:
            parts.append("on ground")
        elif feet < 1000:
            parts.append(f"low altitude ({feet:,.0f} ft){source} — departing or landing")
        elif feet < 18000:
            parts.append(f"{feet:,.0f} ft{source}")
        else:
            parts.append(f"FL{feet / 100:,.0f}{source}")
    else:
        parts.append("on ground" if a.on_ground else "altitude unknown")
    if a.velocity_ms is not None:
        parts.append(f"{a.velocity_ms * 1.943844:,.0f} kt")
    if a.heading is not None and not a.on_ground:
        parts.append(f"hdg {a.heading:,.0f}°")
    if a.has_position():
        parts.append(f"{a.latitude:.3f}, {a.longitude:.3f}")
    return " · ".join(parts)


def rate_status() -> dict:
    """What the feed cache and token look like right now (for status replies)."""
    with _lock:
        return {
            "configured": configured(),
            "token_cached": bool(_token["value"]),
            "feed_age_seconds": (round(time.time() - _feed["at"], 1)
                                 if _feed["states"] is not None else None),
            "cached_aircraft": (len(_feed["states"])
                                if _feed["states"] is not None else 0),
            "last_error": _feed["error"],
        }
