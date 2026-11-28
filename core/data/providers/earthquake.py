"""Live earthquake feed for the HUD globe.

Publishes the USGS GeoJSON feed to the ``quakes.snapshot`` topic, which ui.py
forwards to the page's ``window.pySetQuakeData()`` renderer.

Why the USGS feed
    It is public, free, needs no API key, and is updated continuously. The
    ``fdsnws/event/1/query`` endpoint returns standard GeoJSON (the same shape
    every mapping tool already understands), so no translation layer is needed
    beyond flattening the coordinates array.

Design rules
    * A provider must never take the process down. The fetch is wrapped so a
      dead network, a slow USGS, or malformed JSON yields a payload with an
      ``error`` field instead of raising; base._safe_tick only catches the
      exception, and a silent empty globe is worse than a stated reason.
    * Never hammer the endpoint. Earthquakes are queried on a slow interval
      (default 60s): the feed itself updates at that order of magnitude, and
      polling faster only wastes the user's bandwidth.
    * Coordinates come back as [longitude, latitude, depth]. They are split
      into named fields here so the JavaScript never has to remember the order
      -- swapping lat/lng is the classic geo bug.
"""
from __future__ import annotations

import logging

from core.data.providers.base import BaseProvider

log = logging.getLogger(__name__)

# USGS FDSN event query. Ordered oldest-first is the API default; we ask for the
# strongest recent events so the globe shows something meaningful rather than a
# cloud of micro-quakes nobody can see. minmagnitude=2.5 keeps the payload small
# (a few hundred features) while still covering anything a human would notice.
_USGS_URL = (
    "https://earthquake.usgs.gov/fdsnws/event/1/query"
    "?format=geojson&orderby=time&limit={limit}&minmagnitude={minmag}"
)

# A short timeout: the globe is decoration, not a control path, so waiting 30s
# for a stalled socket would just delay every other scheduled tick.
_TIMEOUT_SEC = 12


class EarthquakeProvider(BaseProvider):
    """Polls USGS and publishes the last N events as flat dicts."""

    topic = "quakes.snapshot"
    interval_sec = 60.0

    def __init__(self, bus=None, limit: int = 400, min_magnitude: float = 2.5) -> None:
        super().__init__(bus)
        self._limit = int(limit)
        self._min_magnitude = float(min_magnitude)

    def fetch(self) -> dict:
        """Return ``{"events": [...], "count": n, "source": "USGS"}``.

        On any failure the dict carries ``"error"`` instead of raising, so the
        HUD can state the reason the globe is empty rather than showing nothing.
        """
        import requests  # imported lazily so the module stays importable offline

        url = _USGS_URL.format(limit=self._limit, minmag=self._min_magnitude)
        try:
            resp = requests.get(
                url,
                timeout=_TIMEOUT_SEC,
                headers={"User-Agent": "JARVIS-HUD/1.0 (earthquake globe)"},
            )
            resp.raise_for_status()
            payload = resp.json()
        except Exception as exc:  # network, HTTP status, or JSON decode
            log.warning("USGS fetch failed: %s", exc)
            return {"events": [], "count": 0, "source": "USGS", "error": str(exc)[:200]}

        events = []
        for feature in payload.get("features") or []:
            try:
                coords = feature["geometry"]["coordinates"]  # [lon, lat, depth_km]
                props = feature.get("properties") or {}
                events.append({
                    "id": feature.get("id") or "",
                    "mag": float(props.get("mag") or 0.0),
                    "place": props.get("place") or "Unknown location",
                    "time": int(props.get("time") or 0),  # epoch ms
                    "lon": float(coords[0]),
                    "lat": float(coords[1]),
                    "depth": float(coords[2]),
                    "url": props.get("url") or "",
                    "tsunami": bool(props.get("tsunami")),
                })
            except (KeyError, TypeError, ValueError, IndexError):
                # One malformed feature must not discard the whole batch.
                continue

        return {"events": events, "count": len(events), "source": "USGS"}


if __name__ == "__main__":  # manual smoke test: python -m core.data.providers.earthquake
    import json
    provider = EarthquakeProvider()
    result = provider.fetch()
    print(json.dumps({k: v for k, v in result.items() if k != "events"}, indent=2))
    for event in result["events"][:5]:
        print(f"  M{event['mag']:<4} {event['lat']:8.3f},{event['lon']:9.3f}  {event['place']}")
