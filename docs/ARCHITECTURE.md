# Neo — Architecture

This document describes the independent Neo core and how it sits next to the
existing NEXUS runtime. It is written to be read before changing code, not after.

---

## 1. What already exists (and is kept)

The repository already contained a working assistant. Nothing here replaces it;
`jarvis_core/` adds the parts the product spec asks for that did not exist yet.

| Existing subsystem | Where | What it does | Reused by jarvis_core |
|---|---|---|---|
| Model adapters + router | `intelligence/` | 8 providers (Gemini, NVIDIA NIM, OpenAI, Anthropic, OpenRouter, Ollama, LM Studio, custom), deterministic routing, SQLite usage ledger | **Yes** — it *is* the model router |
| Approval tokens | `jarvis/security/approvals.py` | UI-minted, single-use, action-bound tokens | **Yes** — Level 2/3 execution |
| Append-only journal + undo | `core/journal.py`, `core/undo.py` | Durable record of every reversible change | **Yes** — audit trail for tool runs |
| Per-tool permission profiles | `core/permissions.py` | auto / confirm / deny per tool, with a built-in floor | **Yes** — consulted by the Permission manager |
| Long-term memory (JSON) | `memory/memory_manager.py` | Facts, sessions, identity | Kept as-is (voice lane) |
| Self-check / repair | `core/selfcheck/` | Syntax + import scan, staged proposals, snapshots | Kept as-is (codebase lane) |
| Qt shell, island, panels | `jarvis/ui/nexus/` | Main window + Dynamic Island, `Win+J` hotkey | Independent core is available through separate service/API adapters |
| Live voice | `main.py` (Gemini Live) | Real-time audio loop | Kept as-is |
| Background task runner | `core/tasks.py` | Threaded tasks with progress + cancel | **Yes** — long scans |

## 2. What `jarvis_core/` currently adds

```
jarvis_core/
  core/        brain, deterministic intent recognition, decision/routing,
               tool registry and recovery
  memory/      SQLite conversations, facts, tasks, tool runs, events and
               credential redaction
  tools/       PC status, disk scan, duplicate scan, cleanup preview,
               startup, performance, security and health
  education/   bounded 3D scene schemas and reviewed demo scenes
  safety/      action levels, protected-path checks and approval gates
  interface/   headless service layer
  backend/     optional FastAPI health, ask, tool and task endpoints
```

The folders `agents/`, `vision/`, `voice/`, `automation/` and
`integrations/` are not part of the current `jarvis_core` package. JARVIS has
separate legacy voice and screen-analysis features elsewhere in the repository;
those are not yet adapters owned by the independent core. See
`docs/FEATURE_MATRIX.md` for the current coverage and remaining work.

## Neo-specific behavior

- The live voice lane gates microphone audio on the local Vosk wake phrase
  `Neo`. It fails closed when the recognizer/model is unavailable.
- Enabled plugins and live tool declarations are supplied to the assistant
  when a voice session connects. Hand gestures open through the Dynamic Island
  gesture panel and still require camera consent.
- Runtime errors remain in the local Self Repair history. Redacted email
  summaries use the existing local SMTP account and the recipient stored in the
  ignored local `config/error_reporting.json`; failed deliveries are retried on
  the next launch. Feedback is stored locally.
```

### 2.1 Dependency direction

```
backend ──► interface ──► core (brain/orchestrator) ──► tools
                                  │                         │
                                  ├──► safety ◄─────────────┘
                                  ├──► memory (SQLite)
                                  └──► intelligence (router, adapters)
```

Rules enforced by tests:

* Nothing in `jarvis_core/` imports Qt. The UI may import `jarvis_core`; never the reverse.
* `jarvis_core` never reads API keys itself — `intelligence.config` / `core.secrets` do.
* No module writes to a protected system path except through `safety`.

## 3. The brain

`jarvis_core/core/brain.py` is a **deterministic orchestrator with a model as an
optional advisor**. Order of operations for every user turn:

1. **Intent** (the regex/rule catalogue in `jarvis_core/core/intents.py`, always offline).
2. **Tool attempt** — if intent maps to a registered tool, run it directly. This is
   why offline operation works: no model is required to check the CPU, list
   startup apps, scan a folder or open the dashboard.
3. **Model** — only when no tool answered: `intelligence.ModelRouter` picks a
   provider by privacy/complexity/cost/availability, with memory + history in the
   prompt.
4. **Recovery** — a failed step is classified and reported with fallback advice;
   paid model calls are not silently retried.
5. **Record** — the turn, tool runs, and events go to SQLite memory. Agent-run
   records have a table, but there is no specialist-agent package yet.

JARVIS keeps ownership of planning, tool execution, memory, permissions, status
and error handling. A provider outage degrades to offline tools; it never turns
the assistant into a dead chat box.

## 4. Safety levels

| Level | Meaning | Mechanism |
|---|---|---|
| 1 SAFE | read-only diagnostics | runs immediately |
| 2 CONFIRM | file changes, cleanup, installs, settings | `approvals.mint()` from UI, token bound to action digest |
| 3 RESTRICTED | admin, registry, security settings, destruction | Level 2 + explicit warning + protected-path check + backup |

`core/permissions.py` profiles are still honoured (a tool set to `deny` stays denied).
The model can *request*; only the interface can *mint*.

## 5. Runtime repair and release pipeline

core/selfcheck/monitor.py records sanitized Python, logging, asyncio and
background-thread failures in the existing JARVIS SQLite store.
core/selfcheck/service.py provides asynchronous scan, opt-in AI diagnosis,
bounded safe recovery and tests through the existing Nexus bridge. AI output is
explicitly unverified; code proposals are still staged, snapshotted and gated by
the existing confirmation service. Installed builds do not modify bundled
source files.

core/paths.py separates PyInstaller resources from writable user data.
Packaged settings, credentials, memory databases, repair records and logs use
%LOCALAPPDATA%\JARVIS, while source checkouts retain their existing project
paths.

Windows packaging uses a PyInstaller onedir spec and Inno Setup per-user
installer. GitHub tag releases run diagnostics, pytest, packaging and installer
creation. core/update_manager.py performs optional asynchronous GitHub
release checks and requires HTTPS plus a matching SHA-256 before opening a
downloaded installer. Update installation is user initiated.

core/personality.py stores a bounded set of response-style preferences
locally. NEXUS chat and the independent Brain use the same style instructions.
NEXUS emits measured streamed response, provider and total response timings;
these are measurements from actual requests, not estimates.

## 6. Existing screen analysis

Screen and camera analysis currently live in `actions/screen_processor.py` and
the existing assistant runtime. The independent `JarvisService` / Core V1 API
does not expose a screenshot endpoint or capture store yet. Do not infer that a
Core V1 request captures the screen: the existing capture functions must be
called explicitly by their owning UI or voice action.

## 7. Data locations

| Store | Path | Contents |
|---|---|---|
| `jarvis_core` memory | `jarvis_core/data/jarvis_core.db` | conversations, facts, tool runs, tasks, events and agent-run records |
| Usage/cost ledger | `data/intelligence_usage.db` | provider attempts, tokens, estimated cost |
| Journal | `data/journal/journal.jsonl` | append-only change trail |

For a packaged build these writable databases and logs are under
%LOCALAPPDATA%\JARVIS; source checkouts retain the paths shown in the table.
There is no Core V1 screen-capture directory in the current implementation.

None of these store API keys or passwords; `memory/redact.py` scrubs anything
that looks like a credential before it is written.

## 8. Sandbox and desktop control

`core/sandbox_manager.py` owns task workspaces and the optional Docker runner.
It does not run commands on the Windows host. Docker is considered available
only after a local daemon check succeeds; execution uses pre-cached images,
read-only container root, no capabilities, bounded CPU/RAM/processes, and a
single workspace mount. Network is off unless enabled for one task after an
explicit UI confirmation. If Docker is missing or stopped, the UI is in
restricted workspace mode: it can manage temporary files but cannot run code.
See `SANDBOX.md` for the present host status and limitations.

`core/features/computer_use/desktop.py` remains a separate local desktop agent.
It uses Windows accessibility controls, a local Ollama endpoint, one action at
a time, and risk checks. Its optional screenshot preview is captured only after
the user presses **Capture this window**; vision-model screenshots are also
captured only as part of an explicitly requested local task. This feature acts
on the live desktop and is not sandboxed.
