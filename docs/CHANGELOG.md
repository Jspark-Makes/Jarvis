# JARVIS Changelog

## 2026-12-01 — 0.1.22-beta

- Restore the Gemini microphone after offline push-to-talk finishes or fails.

## 2026-11-29 — 0.1.21-beta

- Enable Windows sign-in startup automatically from the installer.
- Register the installed app directly so startup settings can still enable or
  disable it after installation.

## 2026-11-29 — 0.1.20-beta

- Introduce the new NEO dashboard and floating companion styling with the
  supplied NEO brand mark and live controls connected to existing features.
- Keep the command dock wired to real chat, voice, and gesture actions.
- Package this preview under the visible name Neo (Beta).

## 2026-11-29 — 0.1.19

- Keep the first streamed answer visible immediately while limiting repeated full-message redraws to 25 per second and flushing the complete answer at the end.

## 2026-11-29 — 0.1.18

- Rebuilt the floating NEO companion with a hover-revealed glance bar, contextual now-playing display, and a simplified assistant deck.
- Kept live assistant, voice, approval, gesture, tools, and VYNEX controls connected to the existing backend.

## 2026-11-29 — 0.1.17

- Removed the required “Neo” wake phrase. Voice input is available whenever the microphone is unmuted.
- Removed the obsolete wake-word control and cleared old saved wake-word settings during startup.

## 2026-11-29 — 0.1.16

- Start the installed local Ollama service when needed, discover an already
  installed model automatically, and avoid blocking the voice/UI thread.
- Speak a clear acknowledgement when cloud or offline AI is unavailable, and
  recover recognized speech if a live AI stream disconnects before replying.
- Reduce Windows packaging collection for MediaPipe and pywinauto.
- Fix the release workflow's Windows version-resource replacement, which
  previously produced invalid `$10.1.15` metadata and stopped PyInstaller.

## 2026-11-29 — 0.1.14

- Fix Windows release tests for chat takeover logging, sandbox path handling,
  credential-independent provider tests, OpenSky fixtures, exit phrases and
  capability counts.
- Include the curated component datasheets needed by offline component lookup.

## 2026-11-28 — 0.1.13

- Include the existing globe and live-data Python modules in source releases;
  a generic ignore rule had accidentally excluded `core/data` from GitHub.
- Keep the ignore rule scoped to the generated top-level `data` folder so
  runtime caches stay private while application source is published.

## 2026-11-28 — 0.1.12

- Record UI-reported errors in the local self-repair history and send only
  redacted summaries through the existing configured email account; failed
  sends are queued locally for retry.
- Save feedback privately on this PC and queue a redacted email copy using
  the local error-report destination; show a recoverable message if saving
  fails, without leaving the send button disabled.
- Improve Neo branding and voice failure reporting, including a bounded Gemini
  live connection attempt and a local speech fallback.
- Add the static Neo product website and GitHub Pages deployment workflow.
- Verification is limited to focused tests and local diagnostics; live cloud,
  email delivery, and audio output depend on this PC's network and setup.

## 2026-11-28 — Gesture stability follow-up

- Smooth pointing coordinates and require stable frames before gesture
  transitions, reducing cursor jitter and accidental activations.
- Detect swipes against a fixed short-lived anchor so horizontal movements are
  not lost as the hand moves between camera frames.
- Keep gesture camera shutdown asynchronous, expose start/stop/error states in
  the panel, and document camera controls in GESTURE_GUIDE.md.
- Set JARVIS to launch at sign-in and repoint desktop and Start Menu shortcuts
  to the current install. Removed the two older JARVIS app folders; preserved
  Nus Companion and did not modify setup installers.

## 2026-11-23 — 0.1.9

- Set Gemini's request deadline above the API minimum while retaining shorter
  deadlines for other cloud providers.
- Retry incomplete or invalid 3D scene JSON once with a smaller bounded prompt,
  then return a readable UI error instead of recording a high-severity crash.
- Skip remaining models on a provider after a server-side 5xx or broken stream,
  allowing the router to fall back without repeating the same Ollama outage.

## 2026-11-23 — 0.1.8

- Open the NEXUS dashboard as the main workspace while keeping the floating
  companion available at launch.
- Include streamed AI output, cached model-router setup, cloud/offline fallback,
  and first-visible-response/provider timing in the desktop performance view.
- Initialize the companion's VYNEX playlist status consistently, avoiding a
  missing-field error before the player reports its first state.
- Make the offscreen Qt companion test handle displays that do not report a
  monitor name.

## 2026-11-21 — 0.1.7

- Added a Sandbox workspace dashboard with restricted mode clearly separated
  from Docker isolation, bounded project import, selected artifact export,
  network confirmation, cancellation, and local execution history.
- Added a user-triggered selected-window screenshot preview to Computer Use.
- Added tests for workspace boundaries, secret filtering, export confirmation,
  and restrictive Docker launch settings.

## 2026-11-21 — 0.1.6

- Fixed offline voice microphone selection to use JARVIS's verified input
  fallback and preserve captured audio during recoverable PortAudio warnings.

## 2026-11-21 — 0.1.5

- Fixed Gemini chat and assistant requests that include developer instructions
  by explicitly selecting the `v1beta` API in the Google GenAI client.

## 2026-11-21 — 0.1.4

- Reworked Settings into clear tabs so controls have room and do not get clipped.
- Added live Gemini and NVIDIA API checks; NVIDIA can be activated only after
  its saved key passes a real connection test.
- Added an NVIDIA-only routing mode with an honest offline unavailable state.
- Added a bounded speech-speed control for local offline SAPI and browser voice.
- Added a Voice-page Vosk model-folder setup and validation flow, warm model
  reuse between turns, and local deterministic tool handling before Ollama for
  supported offline voice commands.

## 2026-11-21 — 0.1.2

- Simplified the full interface with a compact primary menu and a collapsible
  More menu, calmer dashboard styling, and fewer decorative effects.
- Rebuilt the installer as a fresh version after the 0.1.1 setup reported
  corrupted setup files.

## 2026-11-21

- Pinned PySide6 to 6.9.3 after reproducing a QtCore load failure with 6.12.0
  in a minimal frozen Windows executable; the 6.9.3 frozen QtCore probe passes.
- Added local SQLite error capture and an asynchronous Self-Repair dashboard
  with diagnostics, opt-in unverified AI analysis, component checks, staged
  proposals, approval, rollback, logs and export/delete actions.
- Moved packaged credentials, settings, memory databases, repair data and logs
  to the per-user Local AppData folder while preserving source-checkout paths.
- Added PyInstaller and Inno Setup build inputs, per-user installer, release
  workflow, semantic version metadata, update channel preferences and HTTPS /
  SHA-256 checked GitHub release downloads.
- Added locally configurable JARVIS response style and measured streamed chat
  timing indicators.
- Release signing and automatic rollback after a broken post-install launch
  remain unconfigured. A real Windows package/install test and release hosting
  setup are still required.

## 2026-11-20

- Refined the existing NEXUS workspace with a quieter Apple-inspired glass
  treatment, clearer system typography, softer cards, and keyboard focus rings.
- Preserved the current companion, pages, controls, provider routing, and 3D
  explanation features; offscreen companion and panel smoke check passed.
- Full pytest rerun could not start because pytest is absent from the active
  Python environment; see `docs/PROJECT_STATUS.md` for verification details.
- Audited Core V1 documentation against the actual package and corrected
  claims about unimplemented agent, vision, voice, automation, and screen APIs.
- Fixed the compact-workspace header collision by hiding the duplicate in-page
  island control when the separate desktop companion owns compact layouts.
- Removed a dead animation-frame callback that was queued on every voice-wave
  tick; the existing 110 ms painter remains the single wave update loop.

## 2026-11-19

- Added native Ollama discovery, test conversation, streaming and stop support.
- Added Ollama server/model controls to NEXUS Settings.
- Connected the NEXUS text chat lane to installed Ollama models first.
- Added real companion state reactions for thinking and speaking chat.

- Fixed independent-core offline system status.
- Fixed duplicate-finder MB conversion.
- Removed a malformed probe script that broke Python diagnostics.
- Added the UI-independent `JarvisService`.
- Added FastAPI Core V1 health, ask, tool and task endpoints.
- Added Core V1 documentation and a 20-department feature matrix.
- Added focused Core V1 service and HTTP tests.
- Verified the complete test suite: 531 tests pass.
- Added a one-shot perspective boot arrival and persistent reduced-motion control.
- Paused island gaze and face/wave animations while the companion is hidden.
- Connected additional success/error/working states to the island's visuals.

## 2026-11-20

- Made the transparent desktop companion the startup surface; the dashboard opens only on request.
- Added mini, pill and compact-chat states with persistent placement, four-corner positioning and topmost control.
- Connected compact chat, installed Ollama model selection, microphone control and tool shortcuts to existing services.
- Kept the workspace resizable and non-maximized by default; closing it returns to the mini companion.
- Enabled lazy-loaded Three.js rendering in Qt WebEngine through SwiftShader software WebGL.
- Verified the full 543-test suite and the embedded Qt 3D rendering path.
- Added one animation state controller and reused a single geometry animation; hidden, paused and reduced-motion states stop decorative work.
- Added automatic NEXUS text routing through the shared model router: Gemini when online and healthy, installed Ollama offline or after Gemini failure.
- Added Gemini streaming through the provider adapter and preserved chat context across provider changes.
- Added online/offline provider status, Gemini test and routing preferences without exposing API keys.
- Added a native JARVIS system-tray menu for companion, workspace, settings, animation and graceful-exit controls.
- Made explicit exit confirm when tasks or a chat response are active; ordinary window close returns to the companion or tray.
- Added persistent reduced-motion/close behavior preferences and chat-history restoration after interface reload.
- Added focused route, stream, animation-state and preference tests; `python -m pytest -q tests` passes 553 tests.
- Offscreen smoke checks passed for the NEXUS page, tray manager and companion lifecycle. Live Gemini and interactive Windows tray/monitor checks remain pending.
