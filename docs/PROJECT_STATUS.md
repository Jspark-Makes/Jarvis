# JARVIS Project Status

Last updated: 2026-11-21

## Settings, API checks and voice preferences — 2026-11-21

- Settings are grouped into tabs (AI, Ollama, Music, API Keys, Updates,
  Appearance and System) so one category uses the available panel width at a
  time while retaining the existing settings controls.
- The API Keys tab offers live Gemini and NVIDIA connection checks. A pending
  key is saved through the existing secret store before the request; NVIDIA
  manual routing is enabled only after a successful live check.
- NVIDIA-only routing now reports a clear unavailable response when the
  provider cannot be reached, rather than silently claiming that it answered.
- Local SAPI and browser speech support a persisted, bounded speech-rate
  preference. Provider-managed Gemini Live speech remains controlled by Gemini.
- NVIDIA activation requires the user to enter a valid key in Settings and
  have a working network connection. No key is embedded in the application.
- Gemini SDK requests using developer instructions now explicitly target
  `v1beta`; the default SDK `v1` route rejected this request field. A focused
  streamed-provider regression test passes.
- Offline voice now reuses its loaded Vosk model between listening turns and
  exposes a model-folder setup field in the Voice page. The selected folder is
  checked for Vosk's `am` and `conf` directories before saving.
- Push-to-talk first checks JARVIS's deterministic local command catalogue,
  whose safety registry still guards state-changing actions, then falls back
  to the configured local Ollama model for open-ended questions. This route
  does not call cloud providers; network-test intents are excluded.
- Offline voice needs an extracted Vosk model and a working local Ollama model.
  The package does not bundle either model, so first-time model setup is still
  required; once installed, recognition and replies stay on the PC.

## Offline voice and guided 3D pass — 2026-11-20

- Added a local push-to-talk path: selected microphone audio is transcribed with
  Vosk, sent only to Ollama under a strict local-only routing policy, and read
  aloud with Windows' local SAPI voice through pyttsx3.
- Local voice explicitly mutes the Gemini microphone before listening and
  leaves it muted afterward. No speech model is downloaded by JARVIS.
- This checkout has the Vosk Python package but no local Vosk model configured;
  offline speech recognition uses the official 40 MB English model under the
  Git-ignored `models/` folder, configured through `vosk_model_path` in the
  local `config/api_keys.json`.
- 3D scene generation and component questions now require a local provider, and
  the scene prompt requests clearer, progressive, component-focused teaching.
- Updated the 3D workspace with soft glass surfaces, camera-like component
  labels and more legible step narration; controls and local demo scenes remain.
- Vosk model loading and local voice readiness pass. In this runtime SAPI could
  not enumerate a Windows voice; the UI falls back to the embedded browser's
  local speech synthesis, which still needs interactive playback verification.

## Latest UI pass — 2026-11-20

- Applied a calmer Apple-inspired glass treatment to the existing NEXUS
  workspace: softer surfaces, less decorative grid/glow, system-style type,
  more comfortable spacing, and visible keyboard focus.
- Kept the existing page structure, controls, accent customization, companion,
  AI routing and 3D scene renderer in place.
- Offscreen companion smoke check passed: QML loaded, expanded to 420×520,
  chat/agents/system/flights panels loaded, and approval notification rendered.
- Full pytest rerun was unavailable in this environment because `pytest` is
  not installed in the active Python 3.12 environment; the repository's
  previously recorded 553-test run remains the latest full-suite result.
- Project diagnostics reported all 15 checks healthy, with no repairs needed.
- Real offscreen NEXUS workspace launch passed; the rendered page loaded and
  the compact-width header no longer overlaps its centered island control.
- Removed an idle animation-frame enqueue from the voice-wave painter; the
  single throttled paint loop remains.
- Corrected the architecture notes where they described Core V1 agent, vision,
  voice, automation, and screen-panel modules that are not present yet.

## Baseline

The repository is an existing working desktop application, not a blank scaffold.
Useful runtime, UI, voice, flight, memory and PC-tool code is preserved.

The independent `jarvis_core` layer now provides the first orchestration baseline:

- deterministic intent recognition
- tool registry and safety-level checks
- offline-first brain
- optional `intelligence` model router
- SQLite conversations, facts, tool runs, agent runs, tasks and events
- secret redaction before memory writes
- health, performance, disk, duplicate, cleanup, startup and security tools

## Backup

Before the independent-core build, commit `78ed68c` captured the working tree.
It is the baseline recovery point.

## Phase 1 — Independent Core

| Item | Status | Evidence |
|---|---|---|
| Intent recognition | Implemented | `jarvis_core/core/intents.py` |
| Independent brain | Implemented | `jarvis_core/core/brain.py` |
| Tool registry | Implemented | `jarvis_core/core/registry.py` |
| Hybrid model router | Implemented | `intelligence/router.py` |
| Provider adapters | Implemented | `intelligence/providers.py` |
| SQLite core memory | Implemented | `jarvis_core/memory/store.py` |
| Offline commands | Implemented | `jarvis_core/core/catalogue.py` |
| Task records | Implemented | SQLite `tasks` table |
| UI-independent service | Implemented | `jarvis_core/interface/service.py` |
| Internal API | Implemented | `jarvis_core/backend/api.py` |
| Ollama model discovery | Implemented | Native `/api/tags` with real installed-model metadata |
| Ollama chat | Implemented | Native `/api/chat`, streaming, stop event and thinking-model handling |
| Ollama Settings | Implemented | Server URL, model selection, refresh, test and set-default controls |

## Phase 2 — Desktop Companion and 3D Explain

| Item | Status | Evidence |
|---|---|---|
| Mini / pill / compact-chat companion | Tested | State-driven QML with Win+J, chat, mic, model and quick actions |
| Desktop placement | Tested | Frameless draggable companion; saved corner/position and configurable topmost |
| Non-intrusive workspace | Tested | Starts with the 68 px companion; workspace opens on demand and returns to mini on close |
| 3D Explain | Tested | Validated plant-cell, CPU and gear-train scenes with local Three.js |
| Qt WebGL rendering | Tested | SwiftShader software WebGL verified in the embedded Qt WebEngine |

## Phase 3 — Stability, Routing and Tray

| Item | Status | Evidence |
|---|---|---|
| Central companion animation state | Implemented and unit-tested | IDLE/listening/thinking/speaking/working, notification, visibility, enable and transition states |
| Stable geometry transitions | Tested | Reuses one animation object, uses easing, snaps safely for reduced-motion/pause, repairs screen bounds |
| Reduced-motion and pause controls | Implemented | Settings persist both preferences; QML and workspace effects honor the controls |
| Automatic Gemini/Ollama text routing | Implemented and unit-tested | Uses `ModelRouter`; Gemini is preferred online, Ollama is used offline and as Gemini fallback |
| Gemini streaming | Unit-tested | Native SDK stream is adapted into the shared router result shape |
| Ollama chat streaming | Existing integration reused | Installed model discovery and native NDJSON stream are used; no model download is triggered |
| AI provider status | Implemented | Provider status is shown in Settings, the workspace event stream and tray tooltip |
| Windows tray actions | Implemented; offscreen-smoke-tested | One `QSystemTrayIcon` manager controls companion, workspace, settings, animation pause, restart and exit |
| Exit/minimize/close behavior | Implemented; lifecycle-smoke-tested | Ordinary close returns to companion or tray; explicit exit is routed through graceful shutdown |
| Conversation preservation on UI reload | Implemented | Chat history remains in the backend and is reloaded by the page |

## Verification

Focused verification for settings, API routing, personality and local voice:
`python -m pytest -q tests/test_nexus_ai_routing.py tests/test_personality.py
tests/test_settings_panel.py tests/test_voice_pipeline.py -k 'not
microphone_pcm_is_sent_as_sample_rate_aware_audio'` passed 53 tests. The
existing realtime audio send test did not finish in this environment, so it was
excluded from this focused run and is not claimed as verified here. The latest
recorded full-suite run before these changes passed 553 tests. The full test
directory excludes backup copies under `output/backups`, which cause duplicate-
module collection errors when invoking bare `pytest -q` at the repository root.

The NEXUS page, tray manager, companion enable/disable, pause/resume and geometry
state transitions passed offscreen smoke checks. Live Gemini, Windows taskbar
visibility/overflow, monitor hot-plug and display-scaling behavior require
credentialed or interactive Windows testing and are not claimed as verified.

## Next Increment

1. Verify tray visibility and multi-monitor recovery on the user's Windows desktop.
2. Test Gemini recovery with a configured API key and a live network.
3. Keep PC actions previewed and approval-gated.
# 2026-11-21 production and self-repair pass

- Implemented a central redacting error monitor with SQLite repair history and
  live dashboard updates.
- Added the Self-Repair dashboard interactions; code changes and snapshot
  restores remain behind the existing approval gate. Installed builds do not
  stage modifications to their packaged source.
- Added Local AppData separation for packaged credentials, preferences,
  databases, logs and repair snapshots.
- Added Windows onedir packaging and a per-user Inno Setup installer, plus a
  fail-closed GitHub release workflow and explicit update UI.
- Added update checks, HTTPS asset download and SHA-256 verification. Releases
  are not signed, and automatic rollback after a failing post-update launch is
  not implemented yet.
- Added shared local personality preferences and real streamed-response timing
  measurements.
- This checkout has no configured Git remote or release source. No installer
  was built here; Python is not available in the current environment.
