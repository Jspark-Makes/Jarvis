# ⚙️ NEO
### The Cross-Platform Personal AI Assistant

[Neo website](https://jspark-makes.github.io/Jarvis/) · [Windows releases](https://github.com/Jspark-Makes/Jarvis/releases)

A real-time voice AI that can hear, see, understand, and control your computer — on any OS. Supports Windows, macOS, and Linux. Built on the Gemini Live API for native audio streaming, delivering zero subscriptions and total digital autonomy.

---

## ✨ Overview

NEO is built to become *yours*. Pick the voice it speaks with, tune the colour of the whole HUD, and watch it power on with a boot chime and a swelling animation like a machine coming to life. The interface now breathes with you too — the waveform and the arc-reactor core pulse to your **real** voice while you speak and to NEO's own voice while it answers.

Created and maintained by **Jspark-Makes**. Voice wake detection uses the local phrase **“Neo”** and keeps audio gated if its Vosk model is unavailable. Error summaries can be sent to the locally configured email recipient; stack traces and credentials are not included. Feedback stays on this PC.

Underneath sits a plugin engine you extend without ever touching the core, native audio that hears the emotion in your voice, knows when you're not talking to it, and can hold one conversation for hours.

It's not just an assistant — it's an extension of your digital life.

---

## 🚀 Capabilities

### Core Features
| Feature | Description |
|---|---|
| 🎙️ Voice Picker | Choose from 5 native Gemini voices and switch live from the UI — no restart |
| 🎨 Live Theming | Recolour the entire HUD from a hue wheel or hex — applied instantly across every panel |
| 〰️ Reactive HUD | Waveform and reactor core pulse to real audio — your mic while listening, NEO while speaking |
| 🧠 Recallable Memory | No size limit and nothing silently forgotten — the prompt carries what fits, the rest is looked up on demand from a local search |
| 👁️ Memory Panel | See every fact NEO has stored about you, when it learned it, and delete any of it in one click |
| ↩️ Undo | Take back what the assistant did — files it moved, renamed, created or wrote, and settings it changed |
| ⚠️ Real Confirmation | Shutdown, restart and WiFi wait for a button **you** press — the model cannot confirm its own irreversible actions |
| 🎧 Audio Device Picker | Choose the microphone and speakers by name, filtered to the short list your OS shows — and measured, so every entry actually works |
| 🔗 Session Continuity | A dropped connection, a voice change or a device change no longer wipes the conversation |
| 🔄 Update Check | On launch, checks a release manifest and tells you when a newer version exists — no telemetry, opt-out with one config key |
| 🧩 Plugin System | Drop a single `.py` file into `plugins/` — NEO learns a new skill on next launch |
| 📝 Learned Procedures | NEO writes down multi-step routines it worked out, and follows them in later sessions (`skills/*.md`) |
| 🎙️ Real-time Voice | Ultra-low latency conversation in any language via Gemini Live API |
| 💓 Affective Dialog | Hears the emotion in your voice and adapts its tone in response |
| 🤫 Proactive Audio | Knows when you're not talking to it — background chatter never triggers a reply |
| ♾️ Unlimited Sessions | Sliding-window context compression — one conversation can last for hours |
| 🖥️ System Control | Launch apps, adjust volume/brightness, WiFi, shortcuts, power — all by voice |
| 🧩 Autonomous Tasks | High-level planning for complex multi-step goals via agent mode |
| 👁️ Visual Awareness | Real-time screen capture and webcam vision piped into your main Gemini session |
| 🧠 Persistent Memory | Deeply remembers projects, preferences, and personal context across sessions |
| ⌨️ Hybrid Input | Seamlessly switch between keyboard typing and voice commands |
| 💬 Chat Panel | Separate conversation from system activity, search displayed messages, and clear the view without resetting the live session |
| 💬 Chat Takeover | Auto-reply to the visible conversation; sent replies appear in the chat panel, where any URLs are clickable |
| 🌅 Morning Briefing | On first boot: greets you, reads the time, recaps yesterday, and fetches live news |
| 🔔 Proactive 2.0 | Time-aware, context-aware check-ins — knows the time of day, your projects, and what you've been discussing |
| 🗓️ Session Memory | Summarises each conversation and mentions it naturally next morning — consumed after use, never repeats |
| 👁️‍🗨️ Background Monitoring | User-configured topic watching — checks for new headlines once a day and alerts naturally |
| 📊 Hardware Monitoring | Continuous CPU, RAM, GPU and temperature telemetry with localized voice alerts |
| 🌤️ Weather Report | Live weather data for your city, personalized from memory |
| 🗺️ Dynamic Content Panel | Scrollable display layer beneath the HUD that renders web results, news, and search data |
| 🔍 Multi-Mode Web Search | `news` / `research` / `price` / `compare` / `search` — Gemini Grounded first, DDG fallback |
| ⏰ Smart Reminders | OS-native scheduled notifications (Windows Task Scheduler / macOS LaunchAgent / Linux systemd) |
| ✈️ Flight Finder | Live flight price and availability lookup |
| 🎮 Game Updater | Checks and triggers game updates on Steam and Epic Games on demand |
| 📂 File Processor | Read, summarize, and answer questions about local files |
| 🎨 Image Studio | Generate images from text or edit an attached JPEG/PNG/WebP reference photo |
| 🎥 Video Rendering | Submit confirmed five-second image-and-text compositions to JSON2Video |
| 💻 Code Helper | Inline code review, debugging, and generation |
| 🌐 Browser Control | Open URLs, navigate tabs, and interact with the browser by voice |
| 📞 WhatsApp Call Agent | Autonomous voice/video calls, in-call dialogue agent, auto-answering, and call notifications |
| 👥 Contact Directory | Smart address book with relationship resolution, nickname matching, and instant WhatsApp linking |
| 📨 Send Message | Compose and send messages through WhatsApp, Telegram, and more |
| 🎬 Movie & TV Streamer | Resolve a spoken title via TMDB (or keyless fallbacks) and play it in the HUD |
| 🎬 YouTube Control | Search, play, and control YouTube playback by voice |
| 🖱️ Desktop Control | Taskbar, window management, and desktop-level operations |
| 🧑‍💻 Silent Language Memory | Detects spoken language on first use — all future sessions adapt automatically |
| 📱 Remote Dashboard | Control the assistant from your phone via QR code pairing |
| ⚡ Auto-Start on Boot | Registers with the OS startup system (registry / LaunchAgent / .desktop) |
| 📋 Clipboard Intelligence | Copy any text → floating panel with Translate / Summarise / Explain / Fix |
| 🪪 Soul File | Your own standing instructions in `SOUL.md` — edit in any text editor, applied next launch |
| 🪪 Assistant Customization | Change the assistant name, your name, voice, and colour from the UI — takes effect immediately |

---

## 🆕 What's New
NEO is about making the assistant feel like *your own* machine. The upgrades here are all universal: no hardcoded values, no bundled asset files, and no assumptions about your language or operating system.

### 📝 Learned Procedures — It Writes Down What It Worked Out
NEO now keeps a `skills/` folder of short markdown notes describing how to do
multi-step tasks it figured out — an unusual file layout, an order of operations
that matters, a workaround it found. It saves them itself through a `record_skill`
tool, and they ride in the system prompt next session so the same task takes fewer
turns. A skill is **advisory only**: it cannot register a tool, run code, or widen
a permission. It steers the model toward tools it already has. Edit the files by
hand any time; they are read fresh at every launch.

### 🎙️ Voice Picker — Give NEO the Voice You Want
NEO is no longer stuck with one voice. Open **⚙ Customise Assistant** and choose between five native Gemini voices — **Charon, Puck, Kore, Fenrir, Aoede** — each with its own character. The switch is live: the session rebuilds itself the instant you apply, so the new voice takes over without you restarting anything, and session resumption keeps your conversation going. The voice names are language-neutral, so the picker reads the same in every locale.

### 🎨 Live Theming — Recolour the Entire Interface
Drag the hue wheel (or type an exact hex code) and the whole HUD re-themes in real time — panels, borders, the reactor core, the waveform, every button. Make it classic arc-reactor cyan, Iron Man gold, hostile red, or anything in between. Your choice is saved and restored on the next launch.

### 〰️ Reactive HUD — The Interface Breathes With the Room
The waveform and the arc-reactor core now respond to **real audio**, not a random animation. While NEO listens, they pulse to your microphone; while NEO speaks, they pulse to its own voice — louder speech, taller bars and a brighter, wider core. When the room goes quiet, everything settles back into a gentle idle ripple. It makes the assistant feel genuinely alive and connected to what's happening.

Every launch now opens with a proper boot: a ~2.4-second cinematic **transform** sound — a reactor spinning up, servos locking into place, and a bright chord confirming "online" — plays as the HUD swells up from a dim point, rings spin up, and a bright pulse sweeps outward. It's synthesized entirely in code (no sound file to ship, identical on Windows, macOS and Linux), and you can turn it on or off any time from the **🔊 BOOT SOUND** toggle in the ⚙ controls. If a machine has no audio output, it simply stays silent — never an error.

> The **🧩 Plugin System** (extend NEO with a single drop-in file), **💓 Affective Dialog**, **🤫 Proactive Audio**, and **♾️ Unlimited Sessions** are all here.

---

## 🔄 The Foundation
These four are the floor the assistant stands on. No new dependencies, no bundled asset files, no hardcoded language, and nothing that assumes one operating system.

No new dependencies. No bundled asset files. No hardcoded language, and nothing that assumes one operating system.

### 🧠 A memory that actually remembers

The store was capped at **2,200 characters — the whole memory, not per entry** — because all of it was pasted into the system prompt on every connect, so growing the memory grew every request. When it filled, the oldest entries were deleted and one line was printed to a console nobody reads. An assistant advertised as remembering "projects, preferences and personal context" was in practice a two-page notepad that quietly forgot your sister's name after a few weeks.

Storage and prompt budget are now separate problems:

* **Nothing is deleted.** The cap is a runaway guard normal use never approaches, and if it is ever hit it says so in the activity log instead of on stdout.
* **The prompt carries a core, not a dump.** Identity in full, then the most recently updated facts, budgeted by two constants in `memory/memory_manager.py`: `PROMPT_CORE_CHARS = 900` for the facts and `PROMPT_INDEX_CHARS = 420` for the key index. Measured at **971 characters total on a memory holding 61 stored facts** — *smaller* than the old whole-store cap, so sessions now connect with fewer tokens than before. A per-category cap (`PROMPT_MAX_PER_CATEGORY = 6`) keeps forty stored preferences from pushing a person's name out of the budget.
* **The rest is fetched on demand.** A `recall_memory` tool searches the full store locally — no network, no second model, well under a millisecond.

The part that is easy to get wrong: **a model cannot look something up if it doesn't know the thing exists.** So the prompt also carries an **index of the keys** it had no room for. Without it, "who is Ayse?" gets "I don't know" while `ayse_sister` sits on disk unread. That index interleaves categories rather than sorting by recency — sorted like the core, a memory with forty preferences pushed the one entry the index existed for off the end.

⚙ → **🧠 MEMORY** shows every stored fact, when it was learned, and a ✕ to forget it. Everything stays in `memory/long_term.json` on your machine.

### 🪪 Teach It Who You Are — `SOUL.md`

The file at the project root is yours. It holds your standing instructions — how
you want things done, your house style, your workflow — and it is folded into the
system prompt at every launch. Edit it in any text editor, save, and the next
session picks it up. No restart, no rebuild, no code.

It sits **after** identity and **before** memory, and that order matters. Identity
first means changing the assistant's name in the UI still wins. Soul before memory
means "how I want things done" colours "what you know", rather than the other way
round. Learned procedures come last, so your standing instructions outrank a note
NEO wrote for itself.

It is deliberately **not** for facts about you. "My sister is called X" belongs in
memory — memory carries a date on every entry, is ranked and budgeted so the
important things always fit, and is searchable through `recall_memory`. `SOUL.md`
is for the things that are not facts: standards, conventions, dislikes. A missing
file is silent and harmless, so you can delete it if you would rather not have one.

### 📝 Learned procedures — it writes down what it worked out

A plugin is a *capability*: you write it, and NEO calls it. A skill is a
*procedure*: a short markdown note saying how to combine tools it already has.
That distinction is the entire design, and it is why skills are safe to let the
assistant write itself.

**A skill can never do anything.** It cannot register a tool, execute code, or
widen a permission. It is text appended to the system prompt — the worst a bad
one can do is give slightly worse advice. It is not a capability grant, so it
does not need a capability gate.

When NEO completes a genuinely multi-step task whose steps were not obvious —
an unusual file layout, an order of operations that matters, a workaround it
discovered — it calls `record_skill` and writes a file to `skills/`. Next session
that procedure is in the prompt, and the task takes fewer turns.

```
skills/
  deploy_static_site.md     ← one file per procedure, plain markdown
  _index.json               ← use counts only, never content
```

Three things it deliberately does:

* **It will not overwrite silently.** Saving over an existing skill is refused
  unless you explicitly ask. A quietly replaced procedure is one you still
  believe is in force.
* **It spends a budget, not a window.** The block is capped at
  `SKILL_BUDGET_CHARS = 1_600` and ranked by how often a skill has actually been
  used, so a note that never helps is the first to stop being injected — not a
  useful one. An oversized skill is skipped whole rather than truncated: half a
  procedure is worse than none, because the model follows the half it got.
* **It adds no new tools.** The injected block says so explicitly, so the model
  follows the steps with tools it already has instead of inventing one named
  after the skill.

`skills/` is a plain folder of plain files. Edit them in any text editor, delete
one by hand, or add your own — they are read fresh at every launch. Nothing here
touches `core/prompt.txt`, which stays static and diffable; skills are appended
to the assembled prompt in `main.py`, exactly the way the memory block is.

> **Why not `plugins/*.md`?** The plugin loader globs `plugins/*.py` and requires
> an importable module with a `PLUGIN` dict and a callable `run()`. A markdown
> file there would be loaded by nothing and rejected by everything, so skills get
> their own directory and their own loader — and the plugin path is untouched.

### ↩️ Undo — it can take back what it did

NEO moves files, renames them, writes to them and changes your settings. None of that had a way back; if it misheard you, the only remedy was to fix it by hand.

Say **"undo"** — in any language — and it reverses its own last action:

| | |
|---|---|
| **Files** | move · rename · create · copy · write · delete · organize desktop |
| **Settings** | volume · brightness · dark mode |

Three things it deliberately does *not* do:

* **It does not guess.** Settings undo reads the current value *before* changing it. Where a platform won't report that value, nothing is registered — an undo that restores a guess is worse than no undo.
* **It does not hoard.** Undoing a write means keeping the old contents in memory, so files over 1 MB are excluded and it says so rather than holding a 200 MB log for the session.
* **It does not delete your files to undo a copy.** The reverse of a copy is removing the copy; the reverse of "create a folder" is removing it *only while it's still empty*.

`organize_desktop` gets special treatment — one command that moves dozens of files, which made it the least reversible thing the assistant could do. It journals every move and puts all of them back in one go, cleaning up the folders it created if they're still empty.

**Undo costs nothing at runtime.** It appends a closure to a list; nothing in it runs unless you ask.

### ⚠️ A confirmation the model can't forge

The old gate read like this:

```python
if action in _DANGEROUS_ACTIONS:            # {"restart", "shutdown"}
    confirmed = str(params.get("confirmed", "")).lower()
```

`confirmed` is a **tool parameter, which means the model fills it in.** Nothing stopped it sending `confirmed=yes` on the first call and nothing checked that a human was ever involved. It was a convention, not a gate. And its coverage was two actions — so `toggle_wifi`, which cuts the assistant's own connection to the Live API and therefore *cannot be asked to undo itself*, went through with no gate at all.

The token is now issued by the interface. Shutdown, restart and WiFi put a banner on the HUD and **return immediately**; the action runs only if you press CONFIRM. Nothing blocks — NEO keeps talking while the banner is up — so this is **cheaper than the old gate**, which burned two tool round trips on every power command.

> The split between the two mechanisms is about reversibility, not about how alarming a word sounds. Anything undoable is done at once; only the genuinely irreversible asks. An assistant that checks with you before turning the volume down is one you stop talking to.

### 🎧 It finally asks which microphone

Both audio streams opened with no device argument at all, so they always took whatever the OS called "default" — and on Windows that *moves on its own* the moment you plug a headset in. "NEO can't hear me" almost always meant "NEO is listening to the webcam".

⚙ → **🎧 AUDIO DEVICES** lets you pick the microphone and the speakers by name. Two things matter more than the dropdown:

**The list is short.** `query_devices()` returns one entry per *device × host API*, not per device — measured on an ordinary Windows machine, **41 entries for what the sound settings show as 4 microphones and 4 speakers.** The same microphone appears four times, under MME, DirectSound, WASAPI and WDM-KS, with nothing to say which is which. That is not a choice, it's a quiz. The picker takes one host API per direction, drops the "Sound Mapper" and "Primary Sound Driver" pseudo-devices that just mean "default", and deduplicates. **41 → 8.**

**Every entry has been measured, not assumed.** The obvious approach is to pick the host API with the nicest names — WASAPI on Windows, which in shared mode **doesn't resample**, so with 16 kHz in and 24 kHz out against 48 kHz hardware every open failed. Adding a rate check and moving to DirectSound passes that test on both sides, and PortAudio's DirectSound **output is a silent sink**: the stream opens, every write returns success in ~0 ms, and not one sample reaches the speakers.

| | write(2.0 s) took | |
|---|---|---|
| MME | **2.02 s** | consumed in real time |
| DirectSound | **0.00 s** | swallowed instantly |

No capability flag reports that. So the app measures it — once per host API per direction, on a background thread at startup, using silence. Two consequences worth stating plainly:

* **Each direction picks its own host API.** On Windows this lands on DirectSound for the microphone and MME for the speakers — a split no amount of reasoning would have produced.
* **The probe runs in the mode the app actually ships.** DirectSound input passes a callback stream and fails a blocking read; probing the wrong mode rejected a microphone that works perfectly.

Your choice is stored **by name, not by index** — indices shift whenever something is plugged in. If the saved device is gone, it falls back to the system default and says so in the log rather than failing to start.

### 🔗 It stops forgetting the conversation when the connection drops

`session_resumption` was switched on in the config and the handle the server sent back was **never read** — so every reconnect started an empty session. A dropped packet, or simply changing the voice, wiped the conversation. "Unlimited sessions" leaked through exactly this hole.

The handle is captured and replayed now. A network blip, or switching your microphone, keeps the conversation intact.

It is held in memory only, deliberately: writing it to disk would make a fresh launch continue yesterday's chat, which sounds appealing but breaks the session-summary flow — a conversation that never ends never produces a summary, and the "yesterday we talked about…" line in the morning briefing silently disappears. Changing the **voice** also starts clean on purpose, since resuming restores the server's session state and would likely bring the old voice back with it.

### 🩹 Fixes that came with it

* **The assistant could die on a log line.** Status lines carry emoji and arrows (`📤 file_controller → Moved: a.txt → Documents/`). On a non-UTF-8 console — cp1254 on a Turkish Windows, cp1251 on a Russian one, cp932 on a Japanese one — printing one raises `UnicodeEncodeError`, and because that print sits *after* the tool's own `try/except`, it escaped into the receive loop and took the session down.
* **Every computer command paid for two model round trips.** `computer_settings` made an *entire second Gemini call, inside the tool*, purely to translate the request into one of its own action names — because the declaration only said "The action to perform", so the model rarely filled it in. When that second call failed, the fallback was `description.lower().replace(" ", "_")`, which turns the Turkish for "turn it down" into `sesi_kis` and straight into "Unknown action". The declaration now names all 56 actions and the rest is spelling tolerance handled locally by `difflib` in microseconds. When nothing matches it suggests real action names instead of dead-ending.
* An unresolvable saved audio device, or one the driver refuses to open, falls back to the system default and says so — on both the microphone and the speakers.
* A rejected session-resumption handle is dropped after one attempt, so an expired handle can never be replayed on every retry and prevent the reconnect it exists to protect.



---

## 🔄 Automatic update check
NEO ships with a small, dependency-free update checker (`core/version.py`).

* It runs **once per launch on a background thread** — a slow or unreachable server
  never delays startup.
* It asks a release manifest (a GitHub "latest release" endpoint or any static JSON)
  for the newest version and compares it with the one you are running.
* When something newer exists, it shows a log line and a content-panel notice. It
  **never** downloads, modifies, or restarts anything behind your back.
* It sends **no user data** — only the current version string.

Enable it by setting `update_manifest_url` in `config/api_keys.json` (or
`UPDATE_MANIFEST_URL` in `core/version.py`) to your releases URL, for example:

```
https://api.github.com/repos/<owner>/<repo>/releases/latest
```

Disable it with `"update_check_enabled": false` in `config/api_keys.json`.

---

## 🗺️ Roadmap
| Milestone | Focus |
|---|---|
| **Core** | Plugin system · affective dialog · proactive audio · unlimited sessions |
| **Current** | Learned procedures (`skills/`) · voice picker · live theming · reactive HUD · automatic update check · TMDB movie streamer |
| **Next** | Plugin files: email · quiz mode · calendar · and more |

---

## ⚡ Quick Start

```bash
git clone https://github.com/<your-username>/NEO.git
cd NEO
pip install -r requirements.txt
copy .env.example .env      # macOS/Linux: cp .env.example .env
# edit .env -> GEMINI_API_KEY=your-key
python main.py
```

**API keys live in `.env`, not in `config/`.** Copy `.env.example` to `.env` and
set **`GEMINI_API_KEY`** (get one at https://ai.google.dev/gemini-api/docs/api-key).
Every other key — OpenRouter, TMDB, MapTiler, Telegram, OpenWA, Home Assistant,
JSON2Video, OpenSky — is optional and documented inside `.env.example`. If the
Gemini key is missing or still a placeholder, `main.py` stops immediately with a
message telling you which file to edit; it will not start a session with an
invalid key.

`.env` is git-ignored. Upgrading from an older checkout that kept keys in
`config/api_keys.json`? Run `python scripts/migrate_secrets_to_env.py` once — it
moves them into `.env`, clears the JSON, and prints a redacted report.

> 🔑 **Rotate anything that was ever stored in plaintext.** Earlier versions kept
> keys in `config/api_keys.json` and `flight_tracker/credentials.json`. If you
> ran those versions, revoke and reissue the Gemini, OpenRouter, TMDB, MapTiler
> and OpenSky credentials, then paste the new values into `.env`.

> ⚠️ **Installation Note:** Some OS-specific dependencies are optional. If you hit a
> `ModuleNotFoundError`, install the missing package with `pip install <module_name>`.

---

## 📋 Requirements

| Requirement | Details |
| --- | --- |
| **OS** | Windows 10/11, macOS, or Linux |
| **Python** | 3.11 or 3.12 |
| **Microphone** | Required for voice interaction |
| **Speakers** | Required for voice replies |
| **Gemini API Key** | Free Gemini API key — required (`.env` → `GEMINI_API_KEY`) |
| **TMDB API Key** | Optional — improves movie/TV title resolution (`config/api_keys.json`) |

### API keys
| Key | Where to get it | Required? |
| --- | --- | --- |
| `gemini_api_key` | https://aistudio.google.com/app/apikey | **Yes** |
| `tmdb_api_key` | https://www.themoviedb.org/settings/api | No — the movie/TV tool falls back to keyless search |

> Never commit `config/api_keys.json`. It is already in `.gitignore`.

### Video rendering (optional)
NEO can submit a five-second composition to the JSON2Video cloud API. It
places text over an HTTPS background image (the sample London image by default);
this is not generative video synthesis. Copy `.env.example` to `.env` and set
`JSON2VIDEO_API_KEY` to your account's API key. Keep `.env` local; it is ignored
by Git. Any API key pasted into a chat should be revoked and rotated before use.

```powershell
Copy-Item .env.example .env
notepad .env
```

Each submission requires confirmation because it may consume paid quota. The
API returns a project ID immediately while rendering continues asynchronously;
NEO reports the ID and does not claim that rendering is complete.

---

## 🗂️ Project Structure

```
NEO/
├── main.py                   # Core loop — Gemini Live session, audio I/O, live audio levels, tool dispatch
├── SOUL.md                   # Your own standing instructions — read at every launch, yours to edit
├── ui.py                     # PyQt6 HUD — reactive waveform, boot animation, log panel, plugin manager, camera feed
├── tools/                    # Developer tools (organize.py — project cleanup report)
├── plugins/
│   └── _template.py          # Copy this to write a new plugin — one file, drop in, done
├── skills/                   # Learned procedures (SKILL.md notes) — advisory, injected into the prompt
│   ├── _index.json           # Use counts only; created on first learned skill
│   └── *.md                  # One file per procedure. Yours to edit or delete by hand.
├── actions/
│   ├── web_search.py         # Gemini + DDG parallel search (news, research, price, compare)
│   ├── screen_processor.py   # Screen capture & webcam vision via Gemini Live
│   ├── background_monitor.py # User-configured topic watching — daily DDG check, no crypto
│   ├── proactive.py          # Proactive 2.0 — time/context/rotation-aware check-ins
│   ├── reminder.py           # OS-native scheduled notifications
│   ├── system_monitor.py     # CPU / RAM / GPU / temperature telemetry
│   ├── computer_settings.py  # Volume, brightness, WiFi, power
│   ├── computer_control.py   # Keyboard shortcuts, mouse, window management
│   ├── open_app.py           # Application launcher
│   ├── browser_control.py    # Web browser control
│   ├── file_controller.py    # File system operations
│   ├── file_processor.py     # Document reading and summarization
│   ├── send_message.py       # Messaging integration
│   ├── weather_report.py     # Live weather data
│   ├── flight_finder.py      # Flight search
│   ├── youtube_video.py      # YouTube playback control
│   ├── game_updater.py       # Game update management (Steam / Epic)
│   ├── code_helper.py        # Code review and generation
│   ├── dev_agent.py          # Developer task agent
│   └── desktop.py            # Desktop and taskbar control
├── memory/
│   ├── memory_manager.py     # Load/save long_term.json — sessions, monitors, identity
│   ├── config_manager.py     # api_keys.json access — keys, OS, name, voice, colour, plugin toggles
│   └── long_term.json        # Persistent store (created on first run)
├── core/
│   ├── prompt.txt            # Assistant personality and tool-routing rules
│   ├── version.py            # App version + automatic update checker
│   ├── plugin_loader.py      # Plugin engine — discovery, validation, crash isolation
│   ├── undo.py               # One shared undo stack — actions register how to reverse themselves
│   ├── skills.py             # Learned-procedure engine — parse, validate, budget, inject SKILL.md files
│   ├── confirm.py            # Irreversible-action gate — the token is issued by the UI, not the model
│   └── audio_devices.py      # Microphone / speaker list — filtered, measured, resolved by name
└── config/
    └── api_keys.json         # API key, OS setting, assistant name, user name, voice, UI colour, audio devices
```

---

## 🙏 Credits
Built on Google's **Gemini Live API**, with optional integrations for **TMDB**,
**Playwright**, and more. See `requirements.txt` for the full list.

### On swapping the model
Gemini Live is the real-time voice engine and is **not** a swappable config key. It
depends on Google's bidirectional WebSocket audio protocol; there is no equivalent
API at Anthropic or OpenRouter, so the Live session in `main.py` cannot be pointed
at Claude or GPT by editing configuration. Replacing it would mean building an
audio bridge — STT in, text to the other model, TTS out — which is a different
latency profile and a different project.

What *is* separate: `core/llm_client.py` and `core/coding_client.py` are text
clients, and the text lane genuinely does support other providers. So background
and helper work can run on a non-Gemini model today; the voice loop cannot.

---

## ⚠️ License
Licensed under **[Creative Commons BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/)**
(Licensor: The NEO Project).
Personal, educational, and developer use.
⭐ **Star the repository to support the project.**
