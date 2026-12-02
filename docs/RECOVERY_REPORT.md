# NEO recovery and capability check

Updated: 2026-12-01

## Repairs in this pass

- The self-check excludes `.build-venv` and treats file-size/function-size findings as low-priority maintenance notes instead of runtime errors. Its summary now separates errors from advisory notes.
- Chat action detection now recognizes “generate” and “briefing,” so the new **Morning Briefing** dashboard action reaches the configured, permission-checked tool list through normal chat. The prompt tells NEO not to invent current information.
- Existing Gemini/Ollama routing, tool permissions, skills, plugins and the capability ledger were preserved; no model training is claimed or performed.

## Feature status (verified in this pass)

| Feature | Status | Evidence and limits |
|---|---|---|
| Project self-check | WORKING | All 21 configured diagnostics passed; no repairs required. |
| Capability registry | WORKING | 72 entries parsed; structural validation returned no problems. Statuses remain evidence-based. |
| Chat provider routing | PARTIALLY TESTED | 39 routing and intelligence tests passed, including local routing and tool calls. Live Gemini and Ollama generations were not run. |
| Morning Briefing | PARTIALLY WORKING | Manual dashboard action is wired into tool-enabled chat. Live weather/news/calendar sources and startup briefing audio were not exercised. Startup briefing remains gated by its setting and live session; there is no separate scheduler. |
| Voice input/output | NOT LIVE-TESTED | No microphone, speaker, wake-word or local-model hardware check was completed. Voice pipeline test stalled at a Windows local socketpair case and was stopped. |
| Memory, desktop control, gestures, flight data, updater | NOT RECHECKED LIVE | Existing code and tests remain in place; this pass did not exercise these against a live device/service. |

## Checks run

- Focused routing, intelligence, self-check, capability-registry and NEXUS UI tests: **43 passed**.
- Python compilation for changed Python files: passed.
- Both inline NEXUS JavaScript blocks: `node --check` passed.
- `core.diagnostics --json`: **21 checks passed**, zero errors, zero warnings, zero repairs.
- `git diff --check`: passed (Git printed only its existing LF/CRLF normalization notices).
- Full test suite: not completed; a Windows voice/audio test stalled. No result is claimed for the full suite.

## Remaining verification

Live provider requests, actual Ollama model execution, microphone/speaker playback, live briefing sources, and device-dependent computer/gesture/map functions still need testing on the configured machine. The installed executable was not rebuilt in this pass.
