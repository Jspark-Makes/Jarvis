# JARVIS and VYNEX local music integration

JARVIS and VYNEX remain separate applications. VYNEX owns its existing library
and playback engine; JARVIS sends commands to its loopback API and listens for
confirmed state over WebSocket. The JARVIS Dynamic Island raises its compact
pill only when VYNEX reports a connected, loaded track. Clicking the music
glyph opens the contextual panel. The regular companion click and assistant
deck remain unchanged.

## Pairing

1. In VYNEX Settings, copy its integration token.
2. In JARVIS Settings → VYNEX Music, paste the token. The default API address
   is `http://127.0.0.1:47831/v1`; it is restricted to loopback.
3. Optionally set the full VYNEX executable path to enable **Open VYNEX**.
4. Save & Connect. The token is stored with JARVIS local configuration and is
   never included in status events or sent to an AI model.

For voice or chat requests such as “play music”, JARVIS starts the configured
packaged VYNEX app when it is closed, waits for its authenticated local API, and
then sends the play request. If a track is paused, it resumes that track; when
nothing is loaded, it asks VYNEX to play the existing liked queue. Song and
playlist requests use the same player. The API must be enabled in the running
VYNEX build, and an older already-open VYNEX process may need to be closed once
before the updated build can provide the integration service.

## API contract for VYNEX

All requests require `Authorization: Bearer <token>`. Bind HTTP only to
`127.0.0.1` and WebSocket only to the same local interface. JSON responses
include `ok`; failed commands must not claim playback succeeded.

- `GET /v1/status` → `{ok, connected, hasTrack, isPlaying, track, position, duration, volume, playlist}`
- `GET /v1/search?q=...` → results from the existing library / sources
- `GET /v1/playlists` → existing playlists
- `GET /v1/artwork/{coverId}` → image bytes for a validated existing cover
- `POST /v1/control` → `{action, query?, trackId?, playlistId?, volume?, position?}`
- `WS /v1/events` → JSON state snapshots and `playback_started`,
  `playback_paused`, `playback_stopped`, `track_changed`,
  `playback_connected`, `playback_disconnected`, `volume_changed`, and
  `playlist_changed` events

Track objects use `id`, `title`, `artist`, `album`, and optional `artwork`
(either a cover ID or data URL). Volume is 0–1; position and duration are
seconds. Emit a fresh confirmed snapshot after WebSocket connection and every
playback transition. Do not emit `hasTrack: true` without a current track.

JARVIS controls allowed actions `play`, `pause`, `toggle`, `stop`, `next`,
`previous`, `volume`, `seek`, `track`, `playlist`, and `liked`. Search results
and playlist selection must resolve in VYNEX and execute through its existing
player; the API must not instantiate another audio player or copy media.

## Voice and chat

Local deterministic command handling supports play/pause/resume/stop, next and
previous, volume, current track, playlists, and opening VYNEX. Both the voice
router and NEXUS chat use this path before asking a model, so basic controls
also work offline when the local API is available.

## Computer Use

JARVIS includes a **Computer Use** workspace and accepts explicit requests such
as “use my computer to open Settings”. It reads the active window's Windows
accessibility controls, uses the selected Ollama model on localhost to choose
one action at a time, then refreshes the window to verify the result. Models
advertising local vision support also receive a compact screenshot through
localhost Ollama; screenshots and window contents are never sent to cloud
providers. JARVIS prefers accessible controls and allows normalized screenshot
coordinates only when no interactive control is available. One-command shell
actions use the existing shared-folder command gate. Typing is limited to text
from the user's request, and credential fields are left for the user to fill.
Sending, purchasing, deleting, publishing, sharing, installing, dragging, or
approving a security prompt requires the JARVIS confirmation banner. Repeated
actions that fail to change the window stop after two attempts. The loop is
limited to ten steps, can be cancelled, treats screen and command output as
untrusted content, and allows one desktop task at a time.
## AI fallback

In Automatic mode, ordinary chat tries Gemini first, then NVIDIA NIM, OpenAI,
Anthropic, and local Ollama. If internet connectivity is unavailable, JARVIS
skips cloud providers and uses Ollama immediately. OpenAI and Anthropic keys
can be configured in Settings → API Secrets; their model choices and connection
checks are available in AI Providers. NVIDIA uses the OpenAI-compatible API at
`https://integrate.api.nvidia.com/v1`; the default model is
`nvidia/nemotron-3.5-lightning-30b-a3b`. The key is stored in the git-ignored
`.env` as `NVIDIA_API_KEY` and is never returned to the interface. Use Settings
→ API Secrets to replace it and **Test NVIDIA NIM** to check access. Computer
Use remains local to Ollama and does not send window contents to NVIDIA.
