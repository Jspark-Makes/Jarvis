# Flights in JARVIS NEXUS

Three flight features, three different data sources. They are deliberately
separate, because they can answer different questions and it matters which one
you are looking at.

| Feature | Answers | Source | Needs |
|---|---|---|---|
| **Live aircraft** (globe layer) | Where is an aircraft *right now*? | OpenSky Network state vectors | `OPENSKY_CLIENT_ID` / `OPENSKY_CLIENT_SECRET` |
| **Flight routes** (globe arcs) | Draw a great-circle between two cities | Offline city table (`core/geo/cities.py`) | nothing — no network |
| **Flight finder** | What prices/options exist for a trip? | Web search | nothing extra |

---

## What OpenSky does and does not provide

This is the part people get wrong, so it is stated plainly.

OpenSky publishes **state vectors**: a snapshot of every transponder it heard,
roughly every 5–15 seconds. Each row carries:

- ICAO 24-bit address (a permanent aircraft identifier — *not* a flight number)
- callsign, if the crew entered one
- latitude, longitude
- barometric and geometric altitude
- ground speed and true track
- vertical rate
- on-ground flag
- squawk code

That is the complete list. **It does not carry:**

- ❌ origin or destination airport
- ❌ gate, terminal, or stand
- ❌ scheduled or estimated arrival/departure times
- ❌ delays, cancellations, or airline status
- ❌ aircraft type, registration, or passenger manifest
- ❌ the airline, except indirectly through a callsign prefix

There is no reliable airline schedule, gate, or destination information in this
data — not "missing from JARVIS", but **absent from the source**. No amount of
processing can recover it.

### Why the callsign is not a route

A callsign such as `THY1` is often the flight number, so it reads as "Turkish
Airlines flight 1". That is a reasonable *inference* about the operator, and
JARVIS shows it labelled **"(likely)"** for exactly that reason. It says
nothing about where that aircraft is going this afternoon: callsigns are reused,
ferry flights and repositioning legs run under odd callsigns, and a crew may
enter nothing at all.

For the same reason the aircraft detail card does not show a blank
"Destination" field. A blank field reads as a loading failure. It shows:

> Route not available — this feed carries positions only

### What to use instead for schedules

- **Airline or airport websites / apps** — authoritative, and where the gate
  actually lives.
- **FlightAware / Flightradar24** — richer enrichment, but note that even these
  blend in schedule data from *other* providers; the raw ADS-B payload they
  receive has the same limits as OpenSky's.

JARVIS will not fabricate what it cannot know. If you ask it "where is TK1
going", it will tell you the position and say the destination is not available
from this feed.

---

## How the live layer works

1. **Toggle "Live aircraft"** on the globe panel. The page sends
   `toggleAircraft` to Python; the page itself never polls the network.
2. `jarvis/flights/live.py` starts one daemon poller (`POLL_SECONDS = 12`).
3. Each poll calls the authenticated OpenSky client already in
   `core/features/flight/opensky.py`.
4. Records are transformed into globe-ready form and pushed to the page as
   `pySetAircraft`.
5. The globe draws one GPU point per aircraft — cyan in level flight, green
   climbing, amber descending, grey on the ground.
6. Clicking an aircraft shows its card and its recent trail.

### Rate limits and credentials

Anonymous OpenSky access is heavily throttled. Register a free account and put
the client credentials in `.env`:

```ini
OPENSKY_CLIENT_ID=...
OPENSKY_CLIENT_SECRET=...
```

Without them the layer reports an explicit error rather than silently showing
a stale or empty map.

### Performance choices

| Choice | Why |
|---|---|
| One `PointPrimitive` per aircraft, not one `Entity` | Entities cost orders of magnitude more; an integrated GPU with ~900 aircraft would stutter |
| Thinned to `MAX_AIRCRAFT = 900`, sampled across the globe | Truncating by list order deleted whole regions |
| Trail only for the selected aircraft | ~900 polylines would dominate the frame budget for no gain |
| Polling stops when the layer is switched off | No hidden thread hitting the API all day |

---

## `flight_tracker/`

A standalone Flask app that predates the HUD globe, kept in the repository as a
debugging tool for the OpenSky client in isolation. It is **not** part of the
normal runtime, and its dependency (`flask`) is optional.

```powershell
pip install flask
python flight_tracker/app.py     # http://127.0.0.1:5000
```

It shows the same limitation on screen. If you are reading this file after
running the full app, you do not need it.
