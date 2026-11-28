from flask import Flask, render_template, jsonify
import requests
import os
import time
import threading

app = Flask(__name__)

# OpenSky's public API. Anonymous access is heavily rate-limited; OAuth2 client
# credentials (OPENSKY_CLIENT_ID / OPENSKY_CLIENT_SECRET) give a real feed.
OPENSKY_URL = "https://opensky-network.org/api/states/all"
TOKEN_URL = "https://auth.opensky-network.org/auth/realms/opensky-network/protocol/openid-connect/token"
CACHE_SECONDS = 20
_cache = {"at": 0, "data": None, "error": None}
_lock = threading.Lock()

# Token cache. A failed auth is remembered briefly so a bad secret does not
# hammer the token endpoint on every 20-second poll.
_token_cache = {"value": None, "expires_at": 0, "failed_at": 0}
_TOKEN_FAIL_BACKOFF = 60


def opensky_headers():
    """Use OAuth2 credentials when configured; otherwise try anonymous access."""
    client_id = os.getenv("OPENSKY_CLIENT_ID")
    client_secret = os.getenv("OPENSKY_CLIENT_SECRET")
    ua = {"User-Agent": "JARVIS-Flight-Tracker/1.0"}
    if not client_id or not client_secret:
        return ua

    now = time.time()
    if _token_cache["value"] and now < _token_cache["expires_at"] - 60:
        return {"Authorization": f"Bearer {_token_cache['value']}", **ua}

    # Back off after a failed auth round trip instead of retrying every poll.
    if _token_cache["failed_at"] and now - _token_cache["failed_at"] < _TOKEN_FAIL_BACKOFF:
        raise RuntimeError("OpenSky authentication failed recently; retrying in a moment.")

    try:
        token_response = requests.post(
            TOKEN_URL,
            data={
                "grant_type": "client_credentials",
                "client_id": client_id,
                "client_secret": client_secret,
            },
            timeout=15,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        token_response.raise_for_status()
        token_data = token_response.json()
    except Exception:
        _token_cache["failed_at"] = now
        raise

    _token_cache["failed_at"] = 0
    _token_cache["value"] = token_data["access_token"]
    _token_cache["expires_at"] = now + int(token_data.get("expires_in", 1800))
    return {"Authorization": f"Bearer {_token_cache['value']}", **ua}


def fetch_aircraft():
    now = time.time()
    with _lock:
        if _cache["data"] is not None and now - _cache["at"] < CACHE_SECONDS:
            return _cache["data"], _cache["error"]

    try:
        response = requests.get(OPENSKY_URL, timeout=18, headers=opensky_headers())
        if response.status_code == 429:
            raise RuntimeError("OpenSky rate limit reached. Wait a little and refresh.")
        response.raise_for_status()
        payload = response.json()
        # OpenSky state vector fields:
        # 0 icao24, 1 callsign, 2 origin_country, 3 time_position, 4 last_contact,
        # 5 longitude, 6 latitude, 7 baro_altitude, 8 on_ground, 9 velocity,
        # 10 true_track, 11 vertical_rate, 13 geo_altitude, 14 squawk, 15 spi, 16 position_source
        aircraft = []
        for state in (payload.get("states") or []):
            lon, lat = state[5], state[6]
            if lon is None or lat is None:
                continue
            aircraft.append({
                "icao24": state[0],
                "callsign": (state[1] or "").strip() or "Unknown",
                "country": state[2] or "Unknown",
                "longitude": lon,
                "latitude": lat,
                "altitude_m": state[7],
                "on_ground": bool(state[8]),
                "velocity_ms": state[9],
                "heading": state[10],
                "vertical_rate_ms": state[11],
                "geo_altitude_m": state[13],
                "squawk": state[14],
            })
        with _lock:
            _cache.update({"at": now, "data": aircraft, "error": None})
        return aircraft, None
    except Exception as exc:
        message = str(exc)
        with _lock:
            # Keep last known data if possible, but surface the current error.
            old = _cache["data"] or []
            _cache["error"] = message
        return old, message


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/aircraft")
def aircraft_api():
    aircraft, error = fetch_aircraft()
    return jsonify({
        "aircraft": aircraft,
        "count": len(aircraft),
        "updated_at": int(_cache["at"]) if _cache["at"] else None,
        "error": error,
        "source": "OpenSky Network"
    })


if __name__ == "__main__":
    # Local development server: keep this running only on your own computer.
    app.run(host="127.0.0.1", port=5000, debug=False)
