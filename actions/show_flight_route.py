"""
actions/show_flight_route.py — draw a flight route as an arc on the HUD globe.

WHY THIS EXISTS
    web_ui/index.html gained an arc layer (quakeDrawArcs) with a bridge
    (window.pyShowQuakeArcs), but nothing in Python fed it. A renderer that
    nothing calls bit-rots: no test exercises it and no user ever sees it. This
    is the producer half.

    It is deliberately its own tool rather than a side-effect of flight_finder.
    flight_finder returns a spoken STRING and the tool contract depends on that;
    bending it to also emit coordinates would change a shape the model relies
    on. Here, flight_finder stays exactly as it is and this tool does the drawing
    when the user asks to see the route.

GEOCADING
    core/geo/cities.py — a static, offline table. A route the table does not
    know simply does not draw, which is the honest outcome; a wrong arc is worse
    than no arc. Nothing here touches the network, so the arc appears instantly
    and works when a search service is down.

A1 BEHAVIOUR
    The HUD is switched to the globe view so the arc is visible the moment it is
    asked for (window.pyShowQuakeArcs does the switch, this only supplies data).
"""

from __future__ import annotations

import sys
from pathlib import Path

# Make the project root importable when this file is run directly (its __main__
# test block, or a tool invocation that did not go through main.py). Imported
# normally as ``actions.show_flight_route`` the root is already on the path, so
# this is a no-op there — but without it, running the file standalone fails with
# "No module named 'core'", which is how this was caught.
_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from core.geo.cities import lookup


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Return the great-circle distance in kilometres between two WGS84 points."""
    import math

    radius_km = 6371.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    delta_phi = math.radians(lat2 - lat1)
    delta_lambda = math.radians(lon2 - lon1)
    a = (
        math.sin(delta_phi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda / 2) ** 2
    )
    return 2.0 * radius_km * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def show_flight_route(parameters: dict | None = None, player=None, **_) -> str:
    """Resolve two places and draw the arc between them on the globe.

    parameters:
        origin      (str): departure city or airport code — required
        destination (str): arrival city or airport code — required
        label       (str, optional): text to draw beside the arc
        clear       (bool, optional): True removes any existing arcs

    Returns a spoken-friendly string. Never raises on a missing city — it says
    which end it could not place, so the user can correct it.
    """
    params = parameters or {}

    if params.get("clear"):
        if player and hasattr(player, "show_flight_arcs"):
            player.show_flight_arcs(None)
        return "Cleared the routes from the globe."

    origin      = (params.get("origin") or "").strip()
    destination = (params.get("destination") or "").strip()

    if not origin or not destination:
        return "I need both an origin and a destination to draw the route, sir."

    a = lookup(origin)
    b = lookup(destination)

    # Name the end that failed, rather than a blanket "couldn't do it". The user
    # usually knows which of the two they said unclearly.
    if a is None and b is None:
        return (f"I don't have coordinates for {origin} or {destination}, sir — "
                f"so I can't draw that route.")
    if a is None:
        return f"I don't have coordinates for {origin}, sir — I can't place that end of the route."
    if b is None:
        return f"I don't have coordinates for {destination}, sir — I can't place that end of the route."

    distance_km = _haversine_km(a[0], a[1], b[0], b[1])
    distance_text = f"{distance_km:,.0f} km"
    label = (params.get("label") or f"{origin} \u2192 {destination}").strip()
    arc = {
        "from": [a[0], a[1]],
        "to": [b[0], b[1]],
        "label": f"{label} · {distance_text}",
        "distance_km": round(distance_km, 1),
    }

    if player and hasattr(player, "show_flight_arcs"):
        try:
            player.show_flight_arcs([arc])
        except Exception as e:
            print(f"[flight_route] could not push arc to HUD: {e}")
            return f"I found both cities but could not draw the route: {e}"
        return (
            f"Drawing the route from {origin} to {destination} on the globe, sir. "
            f"Distance is about {distance_text}."
        )
    return (f"{origin} to {destination} is a known route, but the globe view "
            f"isn't available right now. Approximate distance: {distance_text}.")


if __name__ == "__main__":
    print("[TEST] show_flight_route.py")
    print(show_flight_route({"origin": "LAX", "destination": "JFK"}))
    print(show_flight_route({"origin": "London", "destination": "Tokyo"}))
    print(show_flight_route({"origin": "Mars", "destination": "JFK"}))
    print(show_flight_route({"origin": "Mars", "destination": "Atlantis"}))
