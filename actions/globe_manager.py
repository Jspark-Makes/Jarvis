"""Manage the HUD globe view, route overlays, and location focus."""

from __future__ import annotations


def globe_manager(parameters: dict | None = None, player=None, **_) -> str:
    """Open the globe, clear routes, or fly to a known place.

    Supported actions:
      - clear: remove all route overlays
      - show: focus the globe panel
      - zoom: fly the globe camera to a known place
    """
    params = parameters or {}
    action = str(params.get("action") or "show").strip().lower()

    if player is None:
        return "The globe is not available in this context, sir."

    try:
        place = str(params.get("place") or "").strip()
        if action in {"zoom", "fly", "focus", "locate"}:
            if not place:
                return "Tell me which place to zoom to."
            from core.geo.cities import lookup
            point = lookup(place)
            if point is None:
                return f"I don't have coordinates for {place}, sir."
            if hasattr(player, "show_panel"):
                player.show_panel("quakes")
            if not hasattr(player, "eval_js"):
                return "The globe camera is not available in this context, sir."
            height = params.get("height", 900000)
            try:
                height = max(100000, min(15000000, float(height)))
            except (TypeError, ValueError):
                return "The requested zoom distance is invalid, sir."
            player.eval_js(
                f"window.pyFlyGlobe({float(point[0])}, {float(point[1])}, {height});"
            )
            return f"Zooming the globe to {place}."

        if action in {"clear", "remove"}:
            if not hasattr(player, "eval_js"):
                return "The globe route controls are not available in this context, sir."
            player.eval_js("window.pyGlobeClearArcs && window.pyGlobeClearArcs();")
            if hasattr(player, "show_panel"):
                player.show_panel("quakes")
            return "Cleared the route overlays from the globe."

        if action in {"show", "open"}:
            if not hasattr(player, "show_panel"):
                return "The globe panel is not available in this context, sir."
            player.show_panel("quakes")
            return "Opened the globe view."
        return f"Unsupported globe action: {action or 'empty'}."
    except Exception as exc:
        return f"The globe request failed: {exc}"
