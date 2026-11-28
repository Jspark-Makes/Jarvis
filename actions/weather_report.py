# -*- coding: utf-8 -*-
"""
Live weather report with a real HUD forecast panel.

Replaces the old behaviour (open a Google search in the browser) with an actual
forecast: the current conditions plus a three-day outlook are fetched from the
keyless Open-Meteo API and rendered on the JARVIS weather panel, then a spoken
summary is returned to the model.

Open-Meteo needs no API key, which is why it is the provider: JARVIS must be
able to answer "what's the weather" the very first time, without any setup.

The geocoding step maps a city name to coordinates through the Open-Meteo
geocoder; the forecast API itself is then a single GET.
"""

from __future__ import annotations

import json
import urllib.parse
import urllib.request

_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
_GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"

# WMO weather-interpretation codes -> short human text. Only the ones that
# actually occur in practice are mapped; anything unknown falls through to
# "Mixed conditions".
_WMO = {
    0: "Clear sky", 1: "Mostly clear", 2: "Partly cloudy", 3: "Overcast",
    45: "Fog", 48: "Freezing fog",
    51: "Light drizzle", 53: "Drizzle", 55: "Heavy drizzle",
    56: "Freezing drizzle", 57: "Freezing drizzle",
    61: "Light rain", 63: "Rain", 65: "Heavy rain",
    66: "Freezing rain", 67: "Freezing rain",
    71: "Light snow", 73: "Snow", 75: "Heavy snow", 77: "Snow grains",
    80: "Rain showers", 81: "Rain showers", 82: "Violent showers",
    85: "Snow showers", 86: "Snow showers",
    95: "Thunderstorm", 96: "Thunderstorm, hail", 99: "Thunderstorm, hail",
}


def _wmo_text(code) -> str:
    try:
        return _WMO.get(int(code), "Mixed conditions")
    except (TypeError, ValueError):
        return "Mixed conditions"


def _http_json(url: str, timeout: float = 8.0):
    # A short timeout and one retry: the spoken answer must not hang the session
    # on a flaky network, and a single lost packet should not kill the report.
    last_error = None
    for _ in range(2):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "JARVIS-HUD/1.0"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as e:
            last_error = e
    raise last_error


def _geocode(city: str):
    """City name -> (lat, lon, resolved name, country). None when not found."""
    q = urllib.parse.quote_plus(city.strip())
    data = _http_json(f"{_GEOCODE_URL}?name={q}&count=1&language=en&format=json")
    results = data.get("results") or []
    if not results:
        return None
    hit = results[0]
    return (
        hit.get("latitude"), hit.get("longitude"),
        hit.get("name", city), hit.get("country", ""),
    )


def _fetch_forecast(city: str):
    """Full forecast payload for a city, or (None, reason) on failure."""
    loc = _geocode(city)
    if not loc:
        return None, f"I could not find a city called '{city}', sir."
    lat, lon, name, country = loc
    params = urllib.parse.urlencode({
        "latitude": lat,
        "longitude": lon,
        "current": "temperature_2m,relative_humidity_2m,apparent_temperature,"
                   "is_day,precipitation,weather_code,wind_speed_10m",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,"
                 "precipitation_probability_max,sunrise,sunset",
        "hourly": "temperature_2m,weather_code",
        "timezone": "auto",
        "forecast_days": "4",
    })
    data = _http_json(f"{_FORECAST_URL}?{params}")
    data["_city"] = name
    data["_country"] = country
    return data, None


def _fmt_current(data: dict) -> str:
    """Compact spoken summary: one or two sentences, no number soup."""
    cur = data.get("current", {})
    daily = data.get("daily", {})
    city = data.get("_city", "your area")
    temp = cur.get("temperature_2m")
    feels = cur.get("apparent_temperature")
    cond = _wmo_text(cur.get("weather_code"))
    wind = cur.get("wind_speed_10m")
    humid = cur.get("relative_humidity_2m")
    parts = [f"In {city} it is currently {cond}"]
    if temp is not None:
        parts.append(f"{round(temp)} degrees")
    if feels is not None and temp is not None and abs(feels - temp) >= 2:
        parts.append(f"feeling like {round(feels)}")
    text = ", ".join(parts) + "."
    wind_kmh = float(wind or 0) * 3.6  # km/h from m/s
    extras = []
    if wind_kmh >= 25:
        extras.append(f"winds around {round(wind_kmh)} kilometres per hour")
    if humid is not None and float(humid) >= 80:
        extras.append(f"humidity at {round(float(humid))} percent")
    if extras:
        text += " " + " with ".join(extras).capitalize() + "."
    # One-line outlook: today's high/low if the daily block made it back.
    tmax = (daily.get("temperature_2m_max") or [None])[0]
    tmin = (daily.get("temperature_2m_min") or [None])[0]
    pop = (daily.get("precipitation_probability_max") or [None])[0]
    if tmax is not None and tmin is not None:
        rain = f", {round(float(pop))} percent chance of rain" if pop else ""
        text += f" Today's high is {round(float(tmax))} with a low of {round(float(tmin))}{rain}."
    return text


def _panel_payload(data: dict) -> dict:
    """Shape the raw API payload for the HUD weather panel."""
    cur = data.get("current", {})
    daily = data.get("daily", {})
    hourly = data.get("hourly", {})
    days = daily.get("time") or []
    times = hourly.get("time") or []
    hour_temps = hourly.get("temperature_2m") or []
    hour_codes = hourly.get("weather_code") or []
    now = cur.get("time") or (times[0] if times else "")
    # Next 12 hours starting at the current hour.
    next_hours = []
    for i, t in enumerate(times):
        if t >= now and len(next_hours) < 12:
            next_hours.append({
                "time": t[11:16] if len(t) >= 16 else t,
                "temp": round(float(hour_temps[i])) if i < len(hour_temps) else None,
                "code": hour_codes[i] if i < len(hour_codes) else 0,
            })
    return {
        "city": f"{data.get('_city', '')}{', ' + data.get('_country') if data.get('_country') else ''}",
        "updated": now.replace("T", " ") if isinstance(now, str) else "",
        "current": {
            "temp": round(float(cur.get("temperature_2m", 0))),
            "feels": round(float(cur.get("apparent_temperature", 0))),
            "humidity": round(float(cur.get("relative_humidity_2m", 0))),
            "wind": round(float(cur.get("wind_speed_10m", 0)) * 3.6),
            "cond": _wmo_text(cur.get("weather_code")),
            "is_day": bool(cur.get("is_day", 1)),
            "precip": float(cur.get("precipitation", 0) or 0),
        },
        "hours": next_hours,
        "days": [
            {
                "date": d,
                "code": (daily.get("weather_code") or [0])[i],
                "max": round(float((daily.get("temperature_2m_max") or [0])[i])),
                "min": round(float((daily.get("temperature_2m_min") or [0])[i])),
                "pop": round(float((daily.get("precipitation_probability_max") or [0])[i])),
                "sunrise": (daily.get("sunrise") or [""])[i][-5:],
                "sunset": (daily.get("sunset") or [""])[i][-5:],
            }
            for i, d in enumerate(days)
        ],
    }


def _push_to_panel(data: dict, player=None) -> None:
    """Render the forecast on the HUD weather panel.

    The panel fetches live data itself for 'open weather'; this push is what
    makes 'what's the weather in Istanbul' paint THIS city immediately. It hops
    through the UI's _eval_js bridge, which marshals onto the GUI thread, so it
    is safe from this worker thread.
    """
    if player is None:
        return
    try:
        payload = json.dumps(_panel_payload(data), ensure_ascii=False)
        # show_panel first so the panel exists, then the data lands on it.
        player.show_panel("weather")
        player.eval_js(f"window.pySetWeatherData({payload});")
    except Exception as e:
        print(f"[Weather] panel push failed: {e}")


def weather_action(
    parameters: dict,
    player=None,
    session_memory=None,
) -> str:
    city = (parameters.get("city") or "").strip()
    when = (parameters.get("time") or "today").strip().lower()

    if not city:
        msg = "Sir, which city should I check the weather for?"
        _log(msg, player)
        return msg

    try:
        data, err = _fetch_forecast(city)
    except Exception as e:
        data, err = None, f"the weather service is unreachable ({e})"

    if data is None:
        msg = f"Sir, {err}." if not err.endswith(".") else f"Sir, {err}"
        _log(msg, player)
        return msg

    # Panel gets the full forecast (works even while JARVIS keeps talking).
    _push_to_panel(data, player)

    spoken = _fmt_current(data)
    if when == "tomorrow" and data.get("daily", {}).get("temperature_2m_max"):
        d = data["daily"]
        tomorrow = _wmo_text((d.get("weather_code") or [0])[1])
        spoken += (f" Tomorrow looks {tomorrow.lower()}, around "
                   f"{round(float(d['temperature_2m_max'][1]))} degrees.")
    elif when == "week" and len(data.get("daily", {}).get("time") or []) > 1:
        days = data["daily"]
        lines = []
        for i, day in enumerate(days.get("time") or []):
            if i == 0:
                continue
            lines.append(
                f"{day}: {_wmo_text((days.get('weather_code') or [0])[i])}, "
                f"{round(float((days.get('temperature_2m_max') or [0])[i]))}/"
                f"{round(float((days.get('temperature_2m_min') or [0])[i]))}"
            )
        if lines:
            spoken += " The next days: " + "; ".join(lines) + "."

    _log(spoken, player)
    return spoken


def _log(message: str, player=None) -> None:
    print(f"[Weather] {message}")
    if player:
        try:
            player.write_log(f"JARVIS: {message}")
        except Exception:
            pass
