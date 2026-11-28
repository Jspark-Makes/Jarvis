"""Live flight data for JARVIS.

    opensky   authenticated OpenSky client: global feed, callsign lookup,
              nearest-aircraft, and the rate/token status the HUD reads.

The project's existing `actions/web_search.py --mode flight` keeps using
adsb.fi for "what is overhead", which needs no credentials and is faster for a
point query. This package is the authenticated path: the whole planet in one
request, so a specific flight can be found wherever it is.
"""

from __future__ import annotations

from core.features.flight import opensky  # noqa: F401

__all__ = ["opensky"]
