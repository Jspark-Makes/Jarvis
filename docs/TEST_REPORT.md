# JARVIS Test Report

Date: 2026-11-20

## Neo voice, reporting and feedback update (2026-11-28)

- Error reporting stores sanitized findings in the local self-repair history;
  reports are delivered asynchronously through the existing local SMTP setup,
  with unsent summaries queued locally for retry.
- Feedback is saved locally and queued to the configured error-report email.
  API keys, passwords, stack traces and unrelated conversation content are not
  included in the email. No live email was sent during this test run.
- Feedback and email reporter tests: **11 passed**. Related voice, wake-word,
  and UI tests: **76 passed, 3 deselected**; the deselected async socket tests
  cannot complete in this restricted Windows runner.
- Offline voice verification: **38/38 checks passed**. Diagnostics: **21
  healthy, 0 repairs**. Live Gemini, Ollama, SMTP delivery, and audible speech
  were not verified; network DNS/Ollama availability and this host's asyncio
  socket restrictions prevent claiming end-to-end voice or email delivery.

## Gesture stability and install refresh (2026-11-28)

- Gesture and NEXUS panel tests: **52 passed, 1 skipped**. The skipped test
  requires the optional webcam tracking modules, which are unavailable in the
  test environment.
- Gesture source compiled successfully. The packaged app was rebuilt and
  copied to the per-user install; installed and built executable SHA-256 hashes
  match. QML panel and bundled Vosk model are present.
- Point smoothing, two-frame gesture stability, swipe direction and swipe
  thresholds are covered by unit tests. Live camera recognition, microphone
  capture, and end-to-end AI response time were not measured in this run.
- Startup, desktop, and Start Menu shortcuts point to the current install.
  Older JARVIS and JARVIS-Updated app folders were removed; Nus Companion
  remains installed and setup installers were left untouched.

## Sandbox and Computer Use follow-up (2026-11-21)

- Sandbox runner status: **Restricted workspace mode** on this machine. Docker
  is not installed; Windows Sandbox is unavailable; WSL reports that its
  environment is not installed. No isolated code execution was claimed.
- Added sandbox lifecycle, import-secret filtering, export confirmation, and
  Docker hardening-flag tests. Docker command execution is not live-verifiable
  on this host and remains an explicit limitation.
- Computer Use already supports local accessibility-based mouse/keyboard
  actions and local Ollama vision when the selected model advertises vision.
  Added an explicit user-triggered selected-window screenshot preview.
- Computer Use and sandbox suites: 63 tests passed after making the Windows
  path assertion correctly case-insensitive.
- Related NEXUS routing, settings, and intelligence suites: 58 tests passed.
- Voice pipeline: 15 passed; one audio-send test could not complete because
  this restricted runner blocks the Windows asyncio loop's local socketpair.
- Combined Computer Use, sandbox, routing, settings, and intelligence run:
  121 passed. Changed Python
  modules compiled and both inline NEXUS scripts passed `node --check`.
- Windows app bundle built to `dist/release-0.1.7/JARVIS`; executable version
  resource verified as 0.1.7. Inno Setup installer compiled successfully.
- Installed JARVIS 0.1.7 to the per-user Programs folder; startup log recorded
  session initialization and 32 loaded plugins. The process remained alive,
  with a responding `JARVIS` window.
- A final `core.diagnostics --json` invocation did not return in the restricted
  runner and was stopped. The focused tests and compile checks above completed.
- The full suite is not claimed passing: prior full-suite execution stalled in
  an asyncio local socketpair test under the current desktop runner.

## Follow-up UI and documentation pass

- `python -m core.diagnostics --json`: 15 checks healthy; no repairs required.
- Project diagnostics' Python compilation check passed for all Python files.
- Offscreen NEXUS workspace launch passed; the home page rendered at the
  minimum 720 px width and the duplicate center pill no longer overlaps the
  workspace header.
- Offscreen companion smoke passed: QML ready, expanded view and four panels
  ready, and approval notification rendered.
- Node parsed both inline JavaScript blocks in `jarvis/ui/nexus/index.html`.
- Full pytest suite could not be rerun because pytest is not installed in the
  available Python 3.12 environment. The 553 passing result below is the last
  recorded full run, not a result from this follow-up pass.

## Summary

- Test directory: 553 tests passed.
- Targeted Core V1, intelligence and safety suite: 32 tests passed.
- `python -m core.diagnostics --json`: all findings healthy.
- `python -m compileall -q jarvis_core intelligence`: passed.
- Browser-rendered startup arrival and post-animation dashboard checked.
- Companion QML, Win+J lifecycle, chat/model bridge and quick actions checked.
- Qt startup/workspace lifecycle smoke test passed; the app starts in mini, opens a normal-sized 3D workspace on request, and returns to mini when that window closes.
- Embedded Three.js canvas obtained a SwiftShader WebGL context without enabling GPU compositing.

## Stability, Routing and Tray Update

- Focused Settings backend: 28 passed.
- Full `python -m pytest -q tests`: 553 passed, 2 dependency deprecation warnings, 203 subtests passed.
- Python compilation checks passed for the changed runtime and test modules.
- Offscreen NEXUS smoke check confirmed page load, AI routing/close controls, tray manager construction, companion state changes, animation pause/resume and enable/disable.
- Gemini streaming and router fallback were exercised with test doubles; offline automatic routing and a connectivity change during a local response were also exercised without network access.
- Bare `python -m pytest -q` cannot collect this repository because backup copies under `output/backups` contain duplicate test module names. Running the intended `tests` directory succeeds.

## Phase 1 Coverage

Tests cover:

- offline system status through the independent brain
- memory conversation persistence and credential redaction
- exact duplicate detection
- persistent Core V1 task creation and updates
- FastAPI health and task endpoints
- hybrid provider routing and adapters
- approval, journal and secret-protection behavior

## External Dependencies

Live Gemini routing requires a configured API key and network; this update did
not claim a live Gemini test. The actual Windows notification-area visibility,
hidden-icons overflow, monitor hot-plug and display-scaling behavior still need
interactive desktop verification.

## Ollama Live Check

The installed server was detected at `http://127.0.0.1:11434`.
JARVIS discovered `lfm3-vl:latest` and completed a real native Ollama chat.
Streaming was also verified with the same model.
# Verification notes — 2026-11-21

Requested release gates: Python diagnostics, complete pytest suite, PyInstaller
build, Inno Setup package, clean Windows installation/startup, real Gemini and
Ollama requests, UI interactions, VYNEX integration, and update/rollback.

Status in this editing environment:

- Python test and diagnostics commands: not run because no Python interpreter is
  installed; the available Windows Store command is only a launcher shim.
- PyInstaller and Inno Setup: not run; no Python or Inno compiler is installed.
- Real provider checks and interactive desktop verification: not run.
- GitHub release and installed updater: not run; this checkout has no configured
  Git remote or release repository.
- Source-level checks and JavaScript parse validation: see final report for the
  checks actually completed.

The release workflow stops if diagnostics, tests, packaging or installer
creation fails. It does not claim an entire UI works merely because an EXE
launches.

## Launcher update — 2026-11-24

The earlier status above is historical. A project-local Python 3.12 environment
was available for this update. The following focused checks were run:

- `py_compile` on launcher services, file utilities, radial UI, JARVIS window,
  command router, dashboard server, messaging dispatcher, secret registry,
  capability registry, and related tests: passed.
- Launcher tests: **10 passed**; secret and capability-ledger tests: **24 passed**.
- Synthetic gesture classification and unavailable-backend/no-camera tests: **6 passed**. Runtime tracking was not started because MediaPipe is not installed.
- Dynamic Island regression tests: **44 passed**.
- Static dispatch-coverage tests: **6 passed**.
- Voice pipeline tests excluding the microphone-device test: **15 passed**.
- Offscreen two-ring radial UI hover, selection, show/close smoke check: passed.
- Pillow image conversion/edit tests and a real FFmpeg temporary-video
  conversion test: passed as part of launcher tests.
- Radial show-path benchmark (offscreen, 30 iterations): **3.85 ms median,
  6.13 ms p95, 19.17 ms max**. This is not a live desktop latency result.

Two wider test paths did not complete and were interrupted after identifying
their blocking test: the dispatch suite stalls at
`test_confirmed_opencode_dispatch_runs_bridge`; the voice suite stalls at
`test_microphone_pcm_is_sent_as_sample_rate_aware_audio`. Neither test is part
of the launcher-specific suite. Global Windows hotkey delivery, actual
multi-monitor behavior, and the packaged EXE were not verified in this run.

## Packaged executable — 2026-11-24

- Final PyInstaller onedir application:
  `dist/JARVIS-2026-11-24/JARVIS/JARVIS.exe`.
- The final package is 1.18 GB across 5,851 files. Keep the adjacent `_internal`
  folder with the executable.
- MediaPipe 0.10.21, OpenCV 4.11, NumPy 1.26, and protobuf 4.25 were checked
  together. `mediapipe.solutions.hands` imported successfully. The packaged
  hand landmark model files and framework bindings are present. No camera was
  activated during packaging.
- The bundled Vosk English model was resolved from the final `_internal/models`
  folder and loaded successfully; no separate Vosk model path is required.
- The final executable launched to a window titled `JARVIS` without a QtCore
  initialization error. First cold launch to its window was **8.78 seconds**
  on this machine; this measures UI startup, not AI answer time.
- Focused voice/model routing, streaming, launcher, gesture, and AI checks:
  **65 passed, 1 skipped, 1 deselected**. Microphone hardware capture was
  skipped.
- The combined legacy dispatch run stalled after its interface, capability,
  and secrets tests; the OpenCode bridge stall remains unresolved.
- The Inno Setup compiler is unavailable here, so no new installer was made.
  API keys, local Ollama models, and FFmpeg are not embedded; they remain
  user-provided/local dependencies. The package does not include `.env` or
  credentials. Live cloud first-token latency was not measured.

## Neo identity, wake word and reporting (2026-11-28)

- Focused wake word, gesture panel, flight/map, and error-report tests: **92 passed, 1 skipped**. The skip is the optional camera-dependent gesture test.
- Project self-check: **21 checks passed, 0 repairs needed**.
- Inline dashboard JavaScript syntax check passed. The onedir build completed at `dist/Neo/Neo.exe` (Neo 0.1.9); the N icon, UI, logo image and Vosk model are bundled.
- The live SMTP test could not resolve the configured Gmail host in this environment (`gaierror`). SMTP settings and the recipient are configured locally; failed report summaries are queued for a later retry and stay in Self Repair.
- A live OpenSky fetch could not reach its token service here. Flight/map transformation and panel tests pass; live aircraft data was not verified.
- The complete test suite was stopped because a Windows async test hung while creating its Proactor event-loop socket pair (`socket.accept`); no assertion failure was reported before the hang.
- Inno Setup is not installed, so no setup installer was produced. The existing installer was not modified.
