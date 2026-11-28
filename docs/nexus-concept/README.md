# JARVIS NEXUS — Interface Concept

A 16:9 desktop concept for the rebuilt JARVIS NEXUS front-end. This folder is a
**design artifact only** — no application code, runtime file or dependency was
changed. The render is `concept.png` (3840 × 2160); `index.html` is the editable
source of the same composition.

## Canvas and grid

| Item | Value |
|---|---|
| Design canvas | 1920 × 1080, rendered at 2× for 4K |
| Header | 64 px — brand, centred Dynamic Island, clock / security / profile |
| Sidebar | 212 px |
| Right rail | 322 px |
| Activity bar | 124 px |
| Gutter | 14 px |
| Corner radius | 14 px panels, 9 px rows, 7 px tiles |

## Palette

The interface is monochrome black plus **one accent**. Every cyan tint is derived
from the accent so a hue wheel / hex picker can re-theme the whole HUD.

| Token | Value | Use |
|---|---|---|
| Void | `#030609` | background |
| Panel | `rgba(7,13,17,.66)` | glass surface |
| Line | `rgba(96,214,240,.13)` | hairline borders |
| Accent | `#3FE7FF` | active state, data, reactor |
| Blue | `#2F7DFF` | gradient partner |
| Ice | `#E9F6FA` | primary text |
| Dim | `#7D96A2` | secondary text |
| Faint | `#42565F` | captions |
| Positive | `#4FF0BD` | nominal / connected |
| Warning | `#FFB648` | needs attention |

No second decorative colour. No large neon fills: glow is reserved for the
reactor, eyes, waveforms and the selected state.

## Typography

- Display: **Segoe UI Variable Display** (offline-safe Windows stack).
- Data / labels: **Cascadia Mono** (Consolas fallback).
- Labels are 7–10 px, uppercase, 0.14–0.24 em tracking.
- One headline only: 35 px, weight 600. Everything else stays quiet.

## Composition

1. **Dynamic Island** — 594 × 48 pill. Reactor, `JARVIS ONLINE`, animated
   waveform, microphone state, current activity. The expanded state adds the
   transcript / voice picker; collapsed state keeps the reactor and waveform.
2. **Sidebar** — the 13 destinations, one active indicator, a `NEXUS CORE`
   summary and a session clock. No nested menus in the default state.
3. **Centre stage** — holographic upper-body robot over a reactor disc and three
   orbit rings, then greeting, then the 72 px voice control. Nine HUD labels at
   the edges give live telemetry without competing with the avatar.
4. **Flight preview** — real Earth texture projected as a lit sphere, selected
   great-circle arcs, aircraft tags, flight list and a route card. The footer
   states the data boundary: positions are OpenSky state vectors; arcs are
   city-pair selections; there is no gate or schedule feed.
5. **Agents** — VS Code, Claude Code, Codex, Cursor, Gemini CLI, JARVIS with
   real status vocabulary (`ACTIVE` / `IDLE`), never a fake “connected”.
6. **System rail** — CPU ring, RAM / GPU / thermal bars, network sparkline,
   battery, storage, uptime, top processes, overall health.
7. **Activity bar** — conversations, agents, background tasks, commands and
   notifications in five equal columns.

## Page map

The concept shows **Home**. The same shell carries all 13 destinations:

`Home · AI Chat · Live Voice · AI Agents · Flight Tracker · Tools · Memory ·
Files · Productivity · Communication · Automation · Security · Settings`

Each destination reuses the panel grammar: a 44 px header with a live-data pill,
a scrollable body, and one primary action. Destinations that need credentials
render a setup card (key field, “Where to get it”, Test button) instead of
sample data.

## Interaction states to implement

- Island: collapsed → expanded on hover/click, speaking, listening, thinking,
  approval-required.
- Panels: idle, loading (skeleton with the same geometry), empty, error with the
  actual reason, and “needs configuration”.
- Hover: border brightens to `rgba(96,214,240,.30)`; no lift or bounce.
- Approval: the island turns amber and expands with **Approve / Deny**, carrying
  the UI-generated token — never a model-invented one.

## Honesty rules visible in the design

- `842 AIRCRAFT` is a live count, not a decorative number.
- Agent rows show `IDLE` when the process is not running.
- The flight card says `NO GATE / SCHEDULE DATA` on its face.
- The mockup's clock, telemetry and task percentages are placeholders; the
  implementation must bind them to real providers or show a setup state.

## Files

```
docs/nexus-concept/
├── concept.png          final 3840 × 2160 render
├── index.html           editable single-file source (no external assets)
└── assets/globe.png     locally rendered lit Earth (no map token needed)
```

The globe was ray-cast from the project's existing
`data/cache/earth_texture_satellite.png`, so the final app can reproduce it
offline with the same texture.
