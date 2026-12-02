# NEO — Capability Ledger

Every capability in the product spec, with a status and the evidence for it.

| Status | Meaning |
|---|---|
| **Tested** | A named automated test covers it **and** it is reached by the live app. |
| **Connected** | Implemented and reaches a real service/device, but needs credentials, hardware or a live session to exercise. Verified only by inspection + a smoke run. |
| **Implemented** | Code exists and is wired into tool dispatch; not yet exercised end-to-end. |
| **Partial** | Works, but misses part of the spec (the missing part is named). |
| **Planned** | Not started, or a stub — never presented to the model as if it worked. |

Rule: a capability **never** moves to Tested on intent. The test named in the
*Evidence* column must exist and pass (`python -m unittest discover -s tests`).

Last updated: Dynamic Bar replacement in progress. Historical phase notes below
describe prior UI versions and must not be read as proof that the new interface
has been tested end to end.

---

## Core tools (41)

| # | Capability | Status | Where | Evidence / notes |
|---|---|---|---|---|
| C1 | Gemini Live bidirectional voice | Connected | `main.py` `JarvisLive` | Config + audio pipeline verified by `scripts/verify_voice.py` (35 checks); the socket itself needs `--live` (spends quota) |
| C2 | Voices: Charon, Puck, Kore, Fenrir, Aoede | Connected | `memory/config_manager.AVAILABLE_VOICES` | `scripts/verify_voice.py` — exact set, voice comes from config not a literal |
| C3 | Switch voice without restart | Tested | `main._on_voice_change` | `tests/test_reconnect.py`, `tests/test_voice_pipeline.py` — in-process rebuild, fresh context |
| C4 | Multilingual + language adaptation | Connected | memory identity + prompt | `scripts/verify_voice.py` — prompt answers in the current message's language, silent detection into memory |
| C5 | Emotion-aware + speech activity | Connected | `_build_config` affective/proactivity | `scripts/verify_voice.py` — config carries both; auto-disabled if the server rejects |
| C6 | Ignore background conversations | Tested | proactive audio + `core/noise_gate.py` | `tests/test_voice_pipeline.py` — calibration permissive, noise rejected, hangover, close |
| C7 | Session resumption after drop | Tested | `core/reconnect.py`, resume handle | `tests/test_reconnect.py`, `tests/test_voice_pipeline.py` — transient vs permanent, grouped unwrap |
| C8 | Voice/text interchangeable | Tested | `main._on_text_command` | `tests/test_dispatch.py`, `scripts/verify_voice.py` — one dispatch path, no second model |
| C9 | Always-on-top Dynamic Bar | Partial | `jarvis/ui/dynamicbar/window.py` | New shell is implemented; Windows visual and tray tests remain |
| C10 | NEO dashboard + floating companion | Partial | `jarvis/ui/dynamicbar/dashboard.html`, `companion.html`, `neo-bridge.js` | User HTML designs now load in separate windows and use the desktop API; Windows visual verification remains |
| C11 | Accent theme | Partial | `jarvis/ui/theme.py`, Dynamic Bar settings | Accent save is wired; palette preview and full settings coverage remain |
| C12 | Audio-reactive waveform + orb | Partial | `DynamicBarUI.set_audio_level` → WebChannel events | Real RMS input is routed; visual behavior requires live session test |
| C13 | Cinematic code-generated boot | Not implemented | — | Not included in the replacement Dynamic Bar |
| C14 | Mic/speaker pick by device name | Implemented | `core/audio_devices.py` | Names, not indices; no headless test yet (needs physical devices) |
| C15 | Chat history in the Dynamic Bar | Partial | `chat.history` API | Existing history is shown; searchable UI and live provider test remain |
| C16 | Clipboard intelligence (translate/summarise/explain/fix) | Partial | `plugins/clipboard_history.py` + `ui/floating.py` | Phase 6: confirm all four actions are wired to the floating panel |
| C17 | Read `SOUL.md` at launch | Tested | `_load_system_prompt` | `tests/test_dispatch.py` — order: identity → soul → memory → skills |
| C18 | Volume / brightness / dark mode / power | Implemented | `actions/computer_settings.py` | Volume + brightness + dark mode on the undo stack |
| C19 | Mouse / keyboard / scroll / screenshots | Implemented | `actions/computer_control.py` | PyAutoGUI, FAILSAFE on |
| C20 | Screen-element detection | Implemented | `computer_control` find-element | |
| C21 | Application launching | Implemented | `actions/open_app.py` | |
| C22 | Wallpaper + desktop organisation | Implemented | `core/features/wallpaper.py`, `actions/desktop.py`, `tools/organize.py` | Organise is multi-file → Phase 2 group undo |
| C23 | CPU / RAM / GPU / temperature | Tested | `actions/system_monitor.py` | `tests/test_system_monitor_telemetry.py` |
| C24 | Monitor configuration | Implemented | `manage_monitor` | |
| C25 | Noise-gate settings | Implemented | `noise_control` | |
| C26 | Safe shutdown | Tested | `core/confirm.py` + `jarvis/security/approvals.py` | `tests/test_approvals.py` — UI-issued token, single-use, action-bound |
| C27 | Autonomous multi-step planning | Tested | `agent_task` | `tests/test_agent_task.py` |
| C28 | Background tasks | Tested | `core/tasks.py` | `tests/test_tasks.py` — cancel, ETA, retention |
| C29 | Python execution + validation | Implemented | `python_eval` sandbox, `python_check` | Sandbox covered indirectly by `tests/test_safety.py`; no dedicated gate test yet |
| C30 | OpenCode developer agent | Tested | `actions/opencode_bridge.py` | `tests/test_opencode_bridge.py` |
| C31 | File CRUD + search | Implemented | `actions/file_controller.py` | |
| C32 | File summarise / Q&A | Implemented | `actions/file_processor.py` | |
| C33 | Disk usage visualisation | Tested | `actions/disk_map.py` | `tests/test_disk_map.py` (stale-refresh fix, Phase 0) |
| C34 | Offline document indexing | Tested | `core/disk_index.py`, `core/features/studying/` | `tests/test_disk_index.py` |
| C35 | Document review / explain | Implemented | `plugins/document_review.py` | |
| C36 | QR code generation | Implemented | `plugins/document_tools.py` | |
| C37 | PDF creation + annotation | Partial | `plugins/pdf_annotator.py` | Creation needs `fpdf2` (now installed; verify in Phase 6) |
| C38 | Real XLSX | Implemented | `plugins/excel_writer.py` | openpyxl |
| C39 | PowerPoint | Implemented | python-pptx | |
| C40 | Web search modes | Tested | `actions/web_search.py` | `tests/test_background_dispatch.py` — news / research / price / compare / search |
| C41 | Browser control | Implemented | `actions/browser_control.py` | Playwright, lazy import |

## Plugins (31)

| # | Plugin | Status | Notes |
|---|---|---|---|
| P1 | calendar_manager | Implemented | Appointments + calendar |
| P2 | notes_manager | Implemented | |
| P3 | task_project_manager | Implemented | |
| P4 | expense_tracker | Implemented | Receipts → expenses |
| P5 | clipboard_history | Implemented | |
| P6 | focus_mode | Implemented | System-wide DND |
| P7 | pomodoro | Implemented | |
| P8 | water_reminder | Implemented | |
| P9 | quiz | Implemented | On-screen quiz |
| P10 | language_tutor | Implemented | Folds tutor mode into the prompt |
| P11 | git_copilot | Implemented | |
| P12 | meeting_recorder | Implemented | Record + transcribe |
| P13 | game_updater | Partial | Promoted to a core tool: `actions/game_updater.py` (used by dispatch). The plugin copy collided with it and is disabled as `plugins/_game_updater_legacy.py`. |
| P14 | macro_automation | Implemented | Record / playback |
| P15 | calorie_counter | Implemented | Camera + estimation |
| P16 | network_tools | Implemented | Diagnostics |
| P17 | document_tools | Implemented | QR, etc. |
| P18 | document_search | Implemented | Index search |
| P19 | document_review | Implemented | |
| P20 | pdf_annotator | Partial | See C37 |
| P21 | excel_writer | Implemented | |
| P22 | rss_digest | Implemented | |
| P23 | stock_tracker | Implemented | Live stock + crypto |
| P24 | movie_streamer | Implemented | TMDB → HUD playback |
| P25 | email_assistant | Connected | SMTP/IMAP; needs credentials |
| P26 | contact_book | Implemented | Nickname matching |
| P27 | telegram_remote | Connected | Needs bot token |
| P28 | chat_takeover | Implemented | Auto-reply + visible takeover |
| P29 | security_vault | Implemented | Encrypted vault |
| P30 | password_audit | Implemented | Bitwarden/1Password CSV, in memory |
| P31 | smart_home | Connected | Home Assistant / Hue / MQTT |

Battery reports, native reminders, weather and YouTube control are **core
actions**, not plugins: `actions/battery_report.py`, `actions/reminder.py`,
`actions/weather_report.py`, `actions/youtube_video.py`.

---

## Cross-cutting requirements

| Requirement | Status | Notes |
|---|---|---|
| Modular architecture | **Partial** | Existing `core/`+`actions/`+`plugins/` is modular; `jarvis/` package lands in Phase 1 |
| PySide6 native UI | **Deviation (D1, approved)** | Keeps PyQt6 + QtWebEngine; documented in README |
| Async / worker threads, no HUD freeze | Implemented | `core/tasks.py`, daemon workers, signal-marshalled bridge |
| Secrets in `.env`, none hardcoded | **Implemented (Phase 0)** | `core/secrets.py`; `tests/test_secrets.py` |
| Capability status per feature | **Implemented (Phase 0)** | this file |
| Settings panel (keys/plugins/permissions/prefs) | Planned | Phase 1 |
| Central permission + approval tokens | **Implemented (Phase 2)** | `jarvis/security/approvals.py`; the banner's button carries a single-use, action-bound token. `tests/test_approvals.py` |
| Journal + group undo across restart | **Implemented (Phase 2)** | `core/journal.py` (append-only JSONL, groups, crash-tolerant). `tests/test_journal.py`, `tests/test_undo_journal.py` |
| Autonomous behaviours individually switchable | Partial | Briefing/monitor/update-check exist; unified block + panel in Phase 8 |

---

## Phase log

The entries below are historical snapshots. The former NEXUS dashboard and
Dynamic Island UI have since been removed; the current desktop interface is
the NEO Dynamic Bar documented in `docs/DYNAMICBAR_PARITY.md`.

| Phase | State | Notes |
|---|---|---|
| 0 — Safety net & hygiene | **Done** | Disk-map stale-refresh fix; git baseline (`612897c`); secrets → `.env` (`core/secrets.py`, migration script); 3.11 grammar gate; 329 tests green |
| 1 — Registry + Settings panel | **Done** | Ledger parses `CAPABILITIES.md`; NEXUS Control panel (keys/plugins/permissions/autonomy/capabilities). Live check 13/13. Fixed: replies dropped a `requestId` so every setting was silently discarded |
| 2 — Permission manager + journal undo | **Done** | Append-only journal; group undo; replay after restart; UI-issued approval tokens. 420 tests |
| 3 — Dynamic Island + HUD identity | **Done** | Native always-on-top island (no focus steal, no second WebEngine); full-palette theming from one accent; hue wheel + hex entry; boot/state/audio mirrored. 449 tests |
| 4 — Voice & conversation hardening | **Done (2 of 8 still need a live session)** | `scripts/verify_voice.py` + `tests/test_voice_pipeline.py`. 35 offline checks pass. C1/C2/C4/C5 stay Connected until `--live` is run with a key. 460 tests |
| 5 — Flights on Cesium + live aircraft | Planned | |
| 6 — Core tool sweep (C9–C41) | Planned | |
| 7 — Plugin sweep (P1–P31) | Planned | |
| 8 — Autonomy + README | Planned | |
