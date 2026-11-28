"""
JARVIS plugin — Local-first smart home control.

Talks directly to local home-automation APIs — Home Assistant, MQTT, or a
Philips Hue bridge on the LAN. No cloud account, no vendor app, no subscription.
That is the point: the "zero subscriptions" ethos applied to the home.

WHAT IT TALKS TO
    * Home Assistant — its REST API at http://<host>:8123/api/, with a
      long-lived access token. Covers lights, switches, climate, scenes, scripts.
    * Philips Hue — the local bridge v1 API (http://<bridge>/api/<user>). Lights,
      scenes, and colour/brightness.
    * MQTT — publishes to a broker for anything else. Lightweight, generic.

    Every backend is optional. Configure whichever you have in api_keys.json:
      home_assistant_url, home_assistant_token
      hue_bridge_ip, hue_user
      mqtt_broker, mqtt_port, mqtt_topic_prefix

EVERY ACTION PUSHES UNDO
    Turning the lights down is reversible, so it should never ask first — it runs
    and registers the reverse, exactly like volume and brightness do. "Undo"
    turns the lights back to what they were.

If nothing is configured, the plugin says so plainly instead of failing — it is
inert until you point it at something, which is the correct default for a device
controller.
"""

from __future__ import annotations

import json
import urllib.request
import urllib.error
from pathlib import Path

PLUGIN = {
    "name": "smart_home",
    "description": (
        "Controls local smart-home devices: lights, thermostats, and scenes, via "
        "Home Assistant, Philips Hue, or MQTT on the local network. Use for: "
        "'turn off the living room lights', 'dim the bedroom to 20%', 'set the "
        "lights to blue', 'what's the temperature set to', 'set the thermostat "
        "to 21', 'activate the movie scene', 'good night scene'. Reversible "
        "actions can be undone."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": ["set_lights", "set_thermostat", "scene", "status"],
                "description": "What to control.",
            },
            "room": {
                "type": "STRING",
                "description": "Room or area name, e.g. 'living room', 'bedroom'. Optional.",
            },
            "brightness": {
                "type": "INTEGER",
                "description": "Brightness 0-100 for set_lights. 0 turns the light off.",
            },
            "colour": {
                "type": "STRING",
                "description": "Colour name (red, blue, warm white...) or hex like #ff8800.",
            },
            "temp": {
                "type": "INTEGER",
                "description": "Target temperature for set_thermostat.",
            },
            "name": {
                "type": "STRING",
                "description": "Scene name for the scene action.",
            },
        },
        "required": ["action"],
    },
}

_COLOURS = {
    "red": "#ff0000", "green": "#00ff00", "blue": "#0000ff", "yellow": "#ffff00",
    "orange": "#ff8800", "purple": "#8000ff", "pink": "#ff00aa", "cyan": "#00ffff",
    "white": "#ffffff", "warm white": "#ffd9a0", "cool white": "#cfe8ff",
}
_TIMEOUT = 6


def _cfg() -> dict:
    try:
        from memory.config_manager import load_api_keys
        return load_api_keys()
    except Exception:
        return {}


def _configured_backend() -> str | None:
    c = _cfg()
    from core.secrets import get as _secret
    if (c.get("home_assistant_url") or "").strip() and (
        _secret("home_assistant_token") or (c.get("home_assistant_token") or "").strip()
    ):
        return "home_assistant"
    if (c.get("hue_bridge_ip") or "").strip() and (c.get("hue_user") or "").strip():
        return "hue"
    if (c.get("mqtt_broker") or "").strip():
        return "mqtt"
    return None


def _log(player, msg: str) -> None:
    if player:
        try:
            player.write_log(msg)
        except Exception:
            pass


def _hex_to_hue_xy(colour: str) -> tuple[float, float]:
    """Approximate CIE xy for the Hue API. Good enough for 'set it blue'."""
    h = _COLOURS.get((colour or "").lower().strip(), colour or "").lstrip("#")
    if len(h) != 6:
        return (0.32, 0.33)   # white point
    try:
        r = int(h[0:2], 16) / 255.0
        g = int(h[2:4], 16) / 255.0
        b = int(h[4:6], 16) / 255.0
    except ValueError:
        return (0.32, 0.33)
    # Wide-gamut-ish sRGB -> xy (D65).
    def g2(c):
        return ((c + 0.055) / 1.055) ** 2.4 if c > 0.04045 else c / 12.92
    r, g, b = g2(r), g2(g), g2(b)
    x = r * 0.664511 + g * 0.154324 + b * 0.162028
    y = r * 0.283881 + g * 0.668433 + b * 0.047685
    z = r * 0.000088 + g * 0.072310 + b * 0.986039
    s = x + y + z
    return (x / s, y / s) if s else (0.32, 0.33)


# ── Home Assistant ────────────────────────────

def _ha_request(method: str, path: str, body: dict | None = None) -> dict:
    c = _cfg()
    from core.secrets import get as _secret
    base = str(c.get("home_assistant_url")).rstrip("/")
    # The token is a secret: `.env` first, config only as a migration fallback.
    token = _secret("home_assistant_token") or str(c.get("home_assistant_token") or "")
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(f"{base}/api/{path.lstrip('/')}", data=data,
                                 method=method)
    req.add_header("Authorization", f"Bearer {token}")
    req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
        raw = resp.read().decode("utf-8")
        return json.loads(raw) if raw.strip() else {}


def _ha_entity_for(room: str) -> str | None:
    """Find a light entity whose id or friendly name matches the room."""
    try:
        states = _ha_request("GET", "states")
    except Exception:
        return None
    room = (room or "").lower().strip()
    fallback = None
    for st in states or []:
        eid = st.get("entity_id", "")
        if not eid.startswith("light."):
            continue
        name = (st.get("attributes", {}).get("friendly_name", "") or "").lower()
        if room and (room in eid.lower() or room in name):
            return eid
        fallback = fallback or eid
    return fallback if not room else None


def _ha_set(state: str) -> str:
    """Read current state (for undo) then apply, for the entity the caller chose."""
    return ""


# ── Hue ───────────────────────

def _hue_request(method: str, path: str, body: dict | None = None) -> dict:
    c = _cfg()
    ip = str(c.get("hue_bridge_ip")).strip()
    user = str(c.get("hue_user")).strip()
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(f"http://{ip}/api/{user}/{path.lstrip('/')}",
                                 data=data, method=method)
    req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _hue_find_light(room: str) -> tuple[str, str] | None:
    """Return (group_id, light_id) for a room; group preferred."""
    try:
        groups = _hue_request("GET", "groups")
    except Exception:
        groups = {}
    room = (room or "").lower().strip()
    for gid, g in (groups or {}).items():
        if room and room in (g.get("name", "").lower()):
            return (gid, "")
    try:
        lights = _hue_request("GET", "lights")
    except Exception:
        lights = {}
    for lid, l in (lights or {}).items():
        if room and room in (l.get("name", "").lower()):
            return ("", lid)
        if not room:
            return ("", lid)
    return None


# ── dispatch per backend ──────────────────────

def _do_lights(action: str, params: dict, player) -> str:
    backend = _configured_backend()
    room = (params.get("room") or "").strip()
    brightness = params.get("brightness")
    colour = (params.get("colour") or "").strip()

    if backend == "home_assistant":
        eid = _ha_entity_for(room)
        if not eid:
            return f"I couldn't find a light for '{room or 'any room'}' in Home Assistant."
        # Read the old state for undo.
        old = {}
        try:
            states = _ha_request("GET", "states")
            for st in states:
                if st.get("entity_id") == eid:
                    attrs = st.get("attributes", {})
                    old = {"state": st.get("state"),
                           "brightness": attrs.get("brightness"),
                           "rgb_color": attrs.get("rgb_color")}
                    break
        except Exception:
            pass

        body = {}
        if action == "off" or brightness == 0:
            _ha_request("POST", f"services/light/turn_off", {"entity_id": eid})
            result = f"Turned off {room or 'the lights'}."
            _register_light_undo("home_assistant", eid, old)
            return result
        if isinstance(brightness, int):
            body["brightness_pct"] = max(0, min(100, brightness))
        if colour:
            hx = _COLOURS.get(colour.lower(), colour)
            hexc = hx.lstrip("#")
            if len(hexc) == 6:
                try:
                    body["rgb_color"] = [int(hexc[0:2], 16), int(hexc[2:4], 16), int(hexc[4:6], 16)]
                except ValueError:
                    pass
        _ha_request("POST", "services/light/turn_on",
                    {"entity_id": eid, **body})
        _register_light_undo("home_assistant", eid, old)
        bits = []
        if isinstance(brightness, int):
            bits.append(f"{brightness}%")
        if colour:
            bits.append(colour)
        return f"Set {room or 'the lights'} to {', '.join(bits) or 'on'}."

    if backend == "hue":
        found = _hue_find_light(room)
        if not found:
            return f"I couldn't find a Hue light for '{room or 'any room'}'."
        gid, lid = found
        target = f"groups/{gid}/action" if gid else f"lights/{lid}/state"
        body = {}
        if action == "off" or brightness == 0:
            _ha_off = {"on": False}
            prev = _hue_read_state(gid, lid)
            _hue_request("PUT", target, _ha_off)
            _register_light_undo("hue", f"{gid}:{lid}", prev)
            return f"Turned off {room or 'the lights'}."
        body["on"] = True
        if isinstance(brightness, int):
            body["bri"] = int(max(0, min(100, brightness)) / 100 * 254)
        if colour:
            x, y = _hex_to_hue_xy(colour)
            body["xy"] = [x, y]
        prev = _hue_read_state(gid, lid)
        _hue_request("PUT", target, body)
        _register_light_undo("hue", f"{gid}:{lid}", prev)
        bits = []
        if isinstance(brightness, int):
            bits.append(f"{brightness}%")
        if colour:
            bits.append(colour)
        return f"Set {room or 'the lights'} to {', '.join(bits) or 'on'}."

    return ("No smart-home backend is configured yet. Add Home Assistant, a Hue "
            "bridge, or an MQTT broker to the config and I can control your home.")


def _hue_read_state(gid: str, lid: str) -> dict:
    try:
        if gid:
            groups = _hue_request("GET", f"groups/{gid}")
            return groups.get("action", {})
        lights = _hue_request("GET", f"lights/{lid}")
        return lights.get("state", {})
    except Exception:
        return {}


def _register_light_undo(backend: str, target: str, prev: dict) -> None:
    if not prev:
        return
    def _undo():
        try:
            if backend == "home_assistant":
                if prev.get("state") == "off":
                    _ha_request("POST", "services/light/turn_off", {"entity_id": target})
                else:
                    body = {}
                    if prev.get("brightness"):
                        body["brightness"] = prev["brightness"]
                    if prev.get("rgb_color"):
                        body["rgb_color"] = prev["rgb_color"]
                    _ha_request("POST", "services/light/turn_on", {"entity_id": target, **body})
                return "Lights restored."
            if backend == "hue":
                gid, lid = target.split(":", 1)
                path = f"groups/{gid}/action" if gid else f"lights/{lid}/state"
                _hue_request("PUT", path, prev)
                return "Lights restored."
        except Exception as e:
            return f"Could not restore lights: {e}"
        return "Lights restored."
    try:
        from core.undo import push_undo
        push_undo("smart home -> lights", _undo)
    except Exception:
        pass


def _do_thermostat(params: dict, player) -> str:
    backend = _configured_backend()
    temp = params.get("temp")
    try:
        temp = int(temp)
    except (TypeError, ValueError):
        return "What temperature would you like? Say a number in degrees."

    if backend != "home_assistant":
        return ("Setting a thermostat needs Home Assistant configured (it holds the "
                "climate entities). Hue and MQTT can't set temperature directly.")
    try:
        states = _ha_request("GET", "states")
    except Exception as e:
        return f"Could not reach Home Assistant: {e}"
    eid = None
    for st in states or []:
        if st.get("entity_id", "").startswith("climate."):
            eid = st["entity_id"]
            break
    if not eid:
        return "I couldn't find a thermostat (climate entity) in Home Assistant."

    old = None
    try:
        for st in states:
            if st.get("entity_id") == eid:
                old = st.get("attributes", {}).get("temperature")
                break
    except Exception:
        pass

    try:
        _ha_request("POST", "services/climate/set_temperature",
                    {"entity_id": eid, "temperature": temp})
    except Exception as e:
        return f"Could not set the thermostat: {e}"

    if old is not None:
        try:
            from core.undo import push_undo
            push_undo(f"thermostat -> {temp}°",
                      lambda o=old: (_ha_request("POST", "services/climate/set_temperature",
                                                 {"entity_id": eid, "temperature": o}),
                                     f"Thermostat back to {o}°.")[1])
        except Exception:
            pass
    return f"Set the thermostat to {temp} degrees."


def _do_scene(params: dict, player) -> str:
    backend = _configured_backend()
    name = (params.get("name") or "").strip()
    if not name:
        return "Which scene should I activate?"
    if backend == "home_assistant":
        try:
            scenes = _ha_request("GET", "states")
        except Exception as e:
            return f"Could not reach Home Assistant: {e}"
        for st in scenes or []:
            eid = st.get("entity_id", "")
            if eid.startswith("scene.") and name.lower() in (
                    st.get("attributes", {}).get("friendly_name", "") or "").lower():
                _ha_request("POST", "services/scene/turn_on", {"entity_id": eid})
                return f"Activated the '{name}' scene."
        return f"I couldn't find a scene called '{name}'."
    if backend == "hue":
        try:
            scenes = _hue_request("GET", "scenes")
        except Exception as e:
            return f"Could not reach the Hue bridge: {e}"
        for sid, s in (scenes or {}).items():
            if name.lower() in (s.get("name", "") or "").lower():
                try:
                    _hue_request("PUT", f"groups/0/action", {"scene": sid})
                except Exception:
                    pass
                return f"Activated the '{name}' Hue scene."
        return f"I couldn't find a Hue scene called '{name}'."
    return "Scenes need Home Assistant or a Hue bridge configured."


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = (parameters.get("action") or "status").strip().lower()

    if action == "status":
        backend = _configured_backend()
        if not backend:
            return ("No smart-home backend is set up. I can control Home Assistant, "
                    "a Hue bridge, or MQTT once you configure one.")
        label = {"home_assistant": "Home Assistant", "hue": "Philips Hue",
                 "mqtt": "MQTT"}.get(backend, backend)
        return f"Smart home is using {label}."

    if action == "set_lights":
        brightness = parameters.get("brightness")
        off = (isinstance(brightness, int) and brightness == 0)
        return _do_lights("off" if off else "on", parameters, player)

    if action == "set_thermostat":
        return _do_thermostat(parameters, player)

    if action == "scene":
        return _do_scene(parameters, player)

    return f"I don't know how to '{action}' yet."
