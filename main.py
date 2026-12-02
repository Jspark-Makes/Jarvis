# -*- coding: utf-8 -*-
# This file contains non-ASCII characters (em-dashes, box-drawing rules) in
# comments and docstrings. Without this declaration Python decodes the source
# with the Windows locale codepage (cp1252 here), the em-dash byte 0x94 is read
# as a quote and silently closes a docstring early — producing bogus
# "invalid character" / "unterminated string" SyntaxErrors far from the cause.
# PEP 563: annotations become strings, so the two `-> types.LiveConnectConfig` /
# `-> types.FunctionResponse` return hints below no longer require `types` to be
# bound at class-definition time. That is what lets the google-genai import be
# deferred without breaking the class body.
from __future__ import annotations

import platform as _platform
import subprocess as _subprocess

# ── Console encoding ─────────────────────────────────────────────────────────
# Windows consoles default to a legacy codepage — cp1254 in Turkey, cp1251 in
# Russia, cp932 in Japan. Printing an emoji there raises UnicodeEncodeError, and
# several of these prints sit inside except handlers, so the handler itself dies
# and skips the recovery code after it. Reconfiguring to UTF-8 with a
# replacement fallback costs nothing and makes the app behave in every locale.
import sys as _sys

for _stream in ("stdout", "stderr"):
    try:
        _s = getattr(_sys, _stream, None)
        if _s is not None and hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass          # pythonw / redirected pipes / anything exotic — never fatal

# ── Nuclear: force CREATE_NO_WINDOW on EVERY subprocess call on Windows ───────
# This patches Popen itself, so no per-file flag is needed anywhere.
if _platform.system() == "Windows":
    _OrigPopen = _subprocess.Popen

    class _Popen(_OrigPopen):
        def __init__(self, args, **kw):
            kw["creationflags"] = kw.get("creationflags", 0) | _subprocess.CREATE_NO_WINDOW
            kw.pop("startupinfo", None)   # drop any stale/shared STARTUPINFO
            super().__init__(args, **                       kw)

    _subprocess.Popen = _Popen

# ─────────────────────────────────────────────────────────────────────────────

import asyncio
from contextlib import asynccontextmanager
import re
import threading
import time
import json
import socket
import sys
import traceback
from datetime import datetime
from pathlib import Path

# Used by the Windows installer to register startup before the normal app UI
# opens. Keep this ahead of the heavyweight AI/UI imports so setup stays quick.
if __name__ == "__main__" and "--enable-autostart" in _sys.argv:
    from core import autostart as _autostart_setup
    from memory.config_manager import _patch_config as _patch_app_config

    _startup_result = _autostart_setup.set_enabled(True)
    if _startup_result.ok and _startup_result.enabled:
        _patch_app_config(autostart_enabled=True)
    else:
        _sys.stderr.write(_startup_result.message + "\n")
        raise SystemExit(1)
    raise SystemExit(0)

# sounddevice is NOT imported here. It was imported and never used in this
# module (verified: the only occurrence of `sd` was the import line), and it
# costs ~430 ms of startup - the single largest remaining item after the action
# modules were deferred. The audio pipeline imports it where it is needed.
import numpy as np
# google-genai is NOT imported here. A cold `from google.genai import types` costs
# ~1.25 s and used to run at module scope, i.e. BEFORE JarvisUI was constructed --
# so the SDK delayed the window appearing. It is now warmed on a background
# thread at the top of main() (see _warm_genai) so the cost overlaps with UI
# construction, and resolved on first use via the module __getattr__ at the
# bottom of this file.
# NEXUS: the old PyQt6 HUD (ui.py) is replaced by the PySide6 Nexus shell.
# `NexusUI` keeps the exact facade main.py already talks to (on_text_command,
# write_log, set_state, show_panel, ...), so nothing below line 66 changes.
#
# Imported LAZILY. `from jarvis.ui.nexus import NexusUI` pulls in the whole Qt
# shell - window, island, panels, service - which measured 430 ms of pure import
# before a single line of main() ran. NexusUI is only constructed inside main(),
# so the import belongs there.
def _nexus_ui():
    from jarvis.ui.nexus import NexusUI
    return NexusUI
from memory.memory_manager import (
    load_memory, update_memory, format_memory_for_prompt,
    save_session_summary, pop_last_session,
    search_memory, set_trim_notifier,
)

# ── Startup cost ────────────────────────────────────────────────────────────
# These action modules used to be imported HERE, at module scope, and between
# them they pulled in pyautogui (~770 ms), cv2 (~320 ms) and sounddevice
# (~560 ms) before a single window existed. Measured: `import main` took 3.3 s
# warm and 10.6 s cold, and the user stares at nothing for all of it.
#
# Every one of them is referenced only from inside a function body, so the
# import can happen on first use instead. `_lazy()` below returns a callable
# that imports the module the first time it is called and then caches the real
# function, so call sites keep reading `open_app(...)` unchanged.
#
# The names that ARE needed at module scope (config getters, plugin loader,
# tool declarations, the audio pipeline) stay eager - they are cheap and are
# used during construction.
def _lazy(module: str, attr: str):
    """Defer `from module import attr` until the first call."""
    import importlib
    cache: dict = {}

    def _call(*args, **kwargs):
        fn = cache.get("fn")
        if fn is None:
            fn = getattr(importlib.import_module(module), attr)
            cache["fn"] = fn
        return fn(*args, **kwargs)

    _call.__name__ = attr
    _call.__qualname__ = attr
    return _call


class _LazyObject:
    """A stand-in for a module-level SINGLETON (call_manager, wallpaper_manager).

    Those are objects, not functions: the code does `call_manager.start()` and
    `call_manager._on_notify = ...`. A function wrapper would break both, so
    this forwards attribute access and assignment to the real object, importing
    it on first touch.
    """

    __slots__ = ("_module", "_attr", "_obj")

    def __init__(self, module: str, attr: str) -> None:
        object.__setattr__(self, "_module", module)
        object.__setattr__(self, "_attr", attr)
        object.__setattr__(self, "_obj", None)

    def _target(self):
        obj = object.__getattribute__(self, "_obj")
        if obj is None:
            import importlib
            obj = getattr(importlib.import_module(object.__getattribute__(self, "_module")),
                          object.__getattribute__(self, "_attr"))
            object.__setattr__(self, "_obj", obj)
        return obj

    def __getattr__(self, name):
        return getattr(self._target(), name)

    def __setattr__(self, name, value):
        setattr(self._target(), name, value)

    def __call__(self, *args, **kwargs):
        return self._target()(*args, **kwargs)

    def __repr__(self) -> str:
        return f"<lazy {object.__getattribute__(self, '_attr')}>"


def _lazy_obj(module: str, attr: str) -> "_LazyObject":
    return _LazyObject(module, attr)


file_processor      = _lazy("actions.file_processor", "file_processor")
flight_finder       = _lazy("actions.flight_finder", "flight_finder")
show_flight_route   = _lazy("actions.show_flight_route", "show_flight_route")
open_app            = _lazy("actions.open_app", "open_app")
weather_action      = _lazy("actions.weather_report", "weather_action")
send_message        = _lazy("actions.send_message", "send_message")
reminder            = _lazy("actions.reminder", "reminder")
computer_settings   = _lazy("actions.computer_settings", "computer_settings")
_capture_camera     = _lazy("actions.screen_processor", "_capture_camera")
_capture_screen     = _lazy("actions.screen_processor", "_capture_screen")
identify_component  = _lazy("actions.identify_component", "identify_component")
draw_schematic      = _lazy("actions.draw_schematic", "draw_schematic")
record_skill_run    = _lazy("actions.record_skill", "run")
check_py            = _lazy("actions.check_py", "check_py")
youtube_video       = _lazy("actions.youtube_video", "youtube_video")
desktop_control     = _lazy("actions.desktop", "desktop_control")
browser_control     = _lazy("actions.browser_control", "browser_control")
file_controller     = _lazy("actions.file_controller", "file_controller")
code_helper         = _lazy("actions.code_helper", "code_helper")
dev_agent           = _lazy("actions.dev_agent", "dev_agent")
web_search_action   = _lazy("actions.web_search", "web_search")
computer_control    = _lazy("actions.computer_control", "computer_control")
game_updater        = _lazy("actions.game_updater", "game_updater")
SystemMonitor       = _lazy("actions.system_monitor", "SystemMonitor")
get_system_status   = _lazy("actions.system_monitor", "get_system_status")
ProactiveEngine     = _lazy("actions.proactive", "ProactiveEngine")
add_monitor         = _lazy("actions.background_monitor", "add_monitor")
remove_monitor      = _lazy("actions.background_monitor", "remove_monitor")
list_monitors       = _lazy("actions.background_monitor", "list_monitors")
monitor_check_all   = _lazy("actions.background_monitor", "check_all")
_fetch_news_sync    = _lazy("actions.web_search", "_news")
from memory.config_manager     import (
    get_brief_enabled, get_voice, get_input_device, get_output_device,
    get_noise_gate_enabled, get_noise_gate_level,
)
from core.plugin_loader        import discover_plugins
from core.tool_declarations    import TOOL_DECLARATIONS
# Deferred: core.audio_pipeline imports sounddevice (~395 ms) and is used only
# inside _run(), so importing it at module scope delayed the window for a
# module nothing touches until the session starts.
audio_pipeline = _lazy_obj("core", "audio_pipeline")
from core                      import confirm as confirm_gate
from core                      import audio_devices
from core                      import permissions as tool_permissions
from core                      import tool_cache
from core.exit_intent import is_goodbye_request
from core                      import noise_gate
from core                      import version as app_version
from core                      import app_logging
from core.exceptions           import ConfigError
AutonomousMind      = _lazy("core.mind.autonomy", "AutonomousMind")
# Singletons: attribute access and assignment must reach the real object.
call_manager        = _lazy_obj("core.features.call_manager", "call_manager")
wallpaper_manager   = _lazy_obj("core.features.wallpaper", "wallpaper_manager")
game_launcher       = _lazy_obj("core.features.game_launcher", "game_launcher")
command_router      = _lazy_obj("core.voice.command_router", "command_router")

# NOTE — the action imports used only by the tool dispatcher moved into
# core/tools_dispatch.py with it, so they are not imported twice. The names
# still needed HERE are kept because _dispatch_action_sync and the
# confirmed-tool path call them directly. Removing an import that nothing
# references is not cosmetic: it saves the whole module import at startup.


# ── Lazy google-genai ───────────────────────────────────────────────────────
# main.py refers to `genai.Client` and `types.*` only inside functions, so the
# SDK does not need to exist at import time. _ensure_genai() binds both names
# into module globals, and _warm_genai() runs it on a background thread during
# startup so the ~1.25 s cost overlaps UI construction instead of delaying the
# first frame.
#
# Why a helper and not PEP 562 __getattr__: __getattr__ only fires for attribute
# access from OUTSIDE the module. Bare `types` references INSIDE main.py use
# ordinary global lookup, which never consults it, so the first version failed
# with "NameError: name 'types' is not defined" at _build_config(). Binding real
# globals is the only form that works for in-module use.
_genai_ready = False


def _ensure_genai() -> None:
    """Import google-genai into module globals, once."""
    global genai, types, _genai_ready
    if _genai_ready:
        return
    from google import genai as _genai_mod
    from google.genai import types as _types_mod
    genai = _genai_mod
    types = _types_mod
    _genai_ready = True


def _warm_genai() -> None:
    """Warm the google-genai import on a daemon thread.

    Called at the very top of main(). Failures are swallowed: if the SDK is
    missing, the real error surfaces later where it can be reported to the user,
    rather than as a traceback inside a background thread nobody is draining.
    """
    def _load():
        try:
            _ensure_genai()
        except Exception:
            pass
    threading.Thread(target=_load, name="genai-warmup", daemon=True).start()


def get_base_dir():
    if getattr(sys, "frozen", False):
        from core.paths import RESOURCE_ROOT
        return RESOURCE_ROOT
    return Path(__file__).resolve().parent

BASE_DIR        = get_base_dir()

# Self-contained working directory. Everything else in the project resolves
# paths from __file__, but a login launch (Run key / LaunchAgent) starts with an
# arbitrary CWD — C:\Windows\System32 on Windows — and any third-party code or
# future relative path would then resolve against the wrong folder.
import os as _os
try:
    _os.chdir(BASE_DIR)
except Exception:
    pass
from core.paths import USER_DATA_DIR
# Ensure JARVIS_USER_DATA_DIR is respected early for frozen builds
import os as _os_paths
_os_paths.environ.setdefault("JARVIS_USER_DATA_DIR", str(USER_DATA_DIR))
API_CONFIG_PATH = USER_DATA_DIR / "config" / "api_keys.json"
PROMPT_PATH     = BASE_DIR / "core" / "prompt.txt"
LIVE_MODEL          = "gemini-3.8-live"
LIVE_API_VERSION    = "v1beta"
LIVE_CONNECT_TIMEOUT = 15.0


@asynccontextmanager
async def _live_connection(client, *, model: str, config):
    """Bound the WebSocket handshake so missing internet cannot leave voice stuck."""
    context = client.aio.live.connect(model=model, config=config)
    session = await asyncio.wait_for(
        context.__aenter__(), timeout=LIVE_CONNECT_TIMEOUT
    )
    try:
        yield session
    except BaseException as exc:
        if not await context.__aexit__(type(exc), exc, exc.__traceback__):
            raise
    else:
        await context.__aexit__(None, None, None)
CHANNELS            = 1
SEND_SAMPLE_RATE    = 16000
RECEIVE_SAMPLE_RATE = 24000
CHUNK_SIZE          = 1024

# RMS below which 16-bit PCM is treated as room silence; above _LEVEL_FULL it
# reads as a full-height waveform. Tuned so ordinary speech lands mid-range and
# the bars still move for a quiet talker — language- and device-independent.
_LEVEL_FLOOR = 60.0
_LEVEL_FULL  = 2600.0


def _pcm_level(samples) -> float:
    """Map a block of int16 PCM samples to a 0.0–1.0 loudness level for the HUD
    waveform. Returns 0.0 on empty/invalid input so it can never raise."""
    try:
        x = np.asarray(samples, dtype=np.float32)
        if x.size == 0:
            return 0.0
        rms = float(np.sqrt(np.mean(x * x)))
    except Exception:
        return 0.0
    if rms <= _LEVEL_FLOOR:
        return 0.0
    return min(1.0, (rms - _LEVEL_FLOOR) / (_LEVEL_FULL - _LEVEL_FLOOR))


def _get_api_key() -> str:
    """Return the configured Gemini API key.

    Raises a clear, actionable error when the key is missing or is still the
    placeholder from api_keys.sample.json. Without this the caller used to get
    back an empty string, genai.Client() raised a bare ValueError, and the
    reconnect loop swallowed it and retried forever.
    """
    # Resolution order is `.env` -> process env -> legacy api_keys.json, all via
    # core/secrets.py: one precedence rule for every credential in the project.
    from core.secrets import get as _secret
    key = _secret("gemini_api_key")

    if not key or key.upper().startswith("PASTE_YOUR"):
        raise ConfigError(
            "No Gemini API key configured. Add GEMINI_API_KEY=... to the .env "
            f"file in {BASE_DIR} (copy .env.example) and restart. Get a key at "
            "https://ai.google.dev/gemini-api/docs/api-key"
        )
    return key


def _load_system_prompt() -> str:
    try:
        return PROMPT_PATH.read_text(encoding="utf-8")
    except Exception:
        return (
            "You are Neo, a private desktop AI assistant created by Jspark-Makes. "
            "Be concise, direct, and always use the provided tools to complete tasks. "
            "Never simulate or guess results — always call the appropriate tool."
        )

_CTRL_RE = re.compile(r"<ctrl\d+>", re.IGNORECASE)

def _clean_transcript(text: str) -> str:
    text = _CTRL_RE.sub("", text)
    text = re.sub(r"[\x00-\x08\x0b-\x1f]", "", text)
    return text.strip()


# ── reconnect classification ─────────────────────────────────────────────────
# The signal exception and the drop classifiers moved to core/reconnect.py.
# The private aliases are kept so every existing call site in this file reads
# exactly as it did before the move — the split is not meant to be visible here.
from core.reconnect import (
    ReconnectSignal as _ReconnectSignal,
    is_reconnect_signal as _is_reconnect_signal,
    is_transient_disconnect as _is_transient_disconnect,
    is_resume_handle_rejection as _is_resume_handle_rejection,
    is_invalid_live_request as _is_invalid_live_request,
    is_invalid_api_key as _is_invalid_api_key,
    keep_context_of as _keep_context_of,
    PENDING_TEXT_TTL as _PENDING_TEXT_TTL,
)



class JarvisLive:

    def __init__(self, ui: JarvisUI):
        app_logging.event("session_init")
        self.ui             = ui
        self._asst_name     = "Neo"   # fixed product name
        self.session              = None
        self.audio_in_queue       = None
        self.out_queue            = None
        self._loop                = None
        self._shutdown_requested = False
        self._is_speaking         = False
        self._speaker_stream      = None
        self._speaking_lock       = threading.Lock()
        self._offline_tts_lock    = threading.Lock()
        self._phone_active        = False   # True while phone mic is streaming; pauses PC mic
        self._pending_vision       = None    # (img_bytes, mime_type, question, angle) to inject after tool response
        self._vision_cam_active    = False   # True if camera was opened for vision → auto-close after response
        self._vision_close_pending = False   # True after vision injected; next turn_complete closes camera
        self._vision_hold_is_screen = False  # True when the panel is showing a still screenshot, not a live feed
        self._vision_last_time     = 0.0     # monotonic time of last screen_process call (cooldown guard)
        self._vision_busy          = False   # True while a vision capture/inject cycle is in flight
        self._interrupted          = False   # True while draining audio after user interrupt
        self.ui.on_text_command   = self._on_text_command
        self.ui.on_remote_clicked = self._make_remote_key
        self.ui.on_interrupt      = self.interrupt
        self.ui.on_exit           = self._request_goodbye
        self.ui.on_voice_change   = self._on_voice_change     # voice picker → rebuild session
        self.ui.on_audio_device_change = self._on_audio_device_change
        self._reconnect_event: asyncio.Event | None = None
        self._reconnect_keep = True   # False → next rebuild drops the resumption handle

        # ── Session resumption ─────────────────────────────────────────
        # The server issues a resumption handle every few seconds and reissues
        # it as the conversation moves on. Before this, session_resumption was
        # switched ON in the config and the update was never read, so the handle
        # was thrown away and EVERY reconnect — a dropped packet, a voice change,
        # switching microphone — started an empty session. "Unlimited sessions"
        # leaked through exactly this hole.
        #
        # Deliberately in RAM only, never written to disk. Persisting it would
        # make a fresh launch continue yesterday's conversation, which sounds
        # appealing but breaks the session-summary flow: _save_session_summary
        # runs at shutdown and the morning briefing pops it the next day. A
        # conversation that never ends never produces a summary, and the
        # "yesterday we talked about…" line silently disappears.
        self._resume_handle: str | None = None
        self._resume_update_received = False
        self._turn_done_event: asyncio.Event | None = None
        self._dashboard     = None
        self._briefing_sent    = False          # morning briefing fires once per process
        self._sys_monitor      = SystemMonitor()  # persistent cooldown state
        self._proactive        = ProactiveEngine()
        self._last_user_speech = time.monotonic()  # updated on every user utterance
        self._session_log: list[str] = []          # conversation turns for end-of-session summary
        # A typed/spoken command that arrived while Live was down. Held in RAM so
        # it can be replayed once the session is back, instead of vanishing into
        # a run_coroutine_threadsafe() against a dead session. Stored WITH the
        # time it was queued and the age is checked at replay, not at write: a
        # reconnect that takes 40s then drops it cleanly with no timer and no
        # background task to expire it, and the comparison happens at the only
        # moment the answer matters.
        self._pending_text: str | None = None
        self._pending_text_at: float     = 0.0
        # Incoming-call auto-reply. The watcher notifies through the same log
        # channel as the mind so there is one place to look.
        call_manager._on_notify = lambda text: self.ui.write_log(f"CALL: {text}")
        call_manager.start()

        self._mind = AutonomousMind(
            tick_sec=60.0,
            plugin_registry=getattr(self, "_plugin_registry", None),
            ui=self.ui,
        )
        # Expose to the HUD so the Mind tab's FORCE OBSERVATION button works.
        self.ui._win.autonomous_mind = self._mind
        self._mind.set_notifier(lambda text: self.ui.write_log(f"MIND: {text}"))
        self._mind.start()

        # Gemini 3.8 Live manages proactive audio itself and does not support
        # the legacy affective-dialog option.
        self._enhanced_live = False
        _core_names = {t["name"] for t in TOOL_DECLARATIONS}
        self._plugin_registry = discover_plugins(
            plugins_dir=BASE_DIR / "plugins",
            core_tool_names=_core_names,
            logger=lambda msg: (print(f"[Plugins] {msg}"), self.ui.write_log(f"SYS: {msg}")),
        )
        # Manual chat uses the same declared tools and guarded dispatcher as
        # voice; it never runs model-supplied shell commands directly.
        nexus_api = getattr(getattr(self.ui, "_win", None), "api", None)
        nexus_chat = getattr(nexus_api, "chat", None)
        if nexus_chat is not None:
            nexus_chat.configure_tools(
                lambda: list(TOOL_DECLARATIONS) + self._plugin_registry.get_tool_declarations(),
                self._execute_chat_tool,
            )
        self.ui.get_plugins = self._plugin_registry.list_for_ui
        self.ui.request_say = self.plugin_say   # plugins: mid-task speech channel
        app_logging.event("plugins_loaded", count=len(self._plugin_registry.list_for_ui()))
        self._start_plugin_watcher()             #16 — live plugin hot reload
        self._start_update_check()               # auto-check for a newer release
        # ── Feature wiring (#13 #17 #18 #19 #20) ─────────────────────────────
        # Permissions and the tool cache are loaded from the same local
        # settings blob used by the rest of the application.
        try:
            _cfg = json.loads(open(API_CONFIG_PATH, encoding="utf-8").read())
        except Exception:
            _cfg = {}
        try:
            tool_permissions.load_from_config(_cfg)
        except Exception as e:
            print(f"[Permissions] config load failed: {e}")
        try:
            tool_cache.configure(_cfg.get("tool_cache_ttls"))
        except Exception:
            pass
        # Clear the old persisted gate so previous installs do not keep
        # blocking live voice behind a wake phrase.
        if "wake_word_enabled" in _cfg or "wake_word_phrase" in _cfg:
            _cfg.pop("wake_word_enabled", None)
            _cfg.pop("wake_word_phrase", None)
            try:
                from memory.config_manager import CONFIG_FILE
                CONFIG_FILE.write_text(json.dumps(_cfg, indent=4), encoding="utf-8")
            except Exception:
                pass
        try:
            # 🎙️ Background-noise suppression. Loaded here so the settings are
            # live for any audio device the session opens, and reapplied on
            # device change below.
            noise_gate.configure(
                enabled=get_noise_gate_enabled(),
                aggressiveness=get_noise_gate_level(),
            )
        except Exception as e:
            print(f"[NoiseGate] config load failed: {e}")

    def stop_mind(self) -> None:
        if getattr(self, "_mind", None):
            self._mind.stop()

    # ── feature bridges (calls / wallpaper / games) ──────────────────────
    def _calls_auto_reply(self, args: dict) -> str:
        action = str(args.get("action", "status")).lower().strip()
        message = str(args.get("message") or "").strip()
        number = str(args.get("number") or "").strip()
        if action == "set":
            return call_manager.set_auto_reply(message or "I'll call you back later.")
        if action == "stop":
            return call_manager.stop_auto_reply()
        if action == "schedule":
            return call_manager.set_schedule(int(args.get("start_hour", 9) or 9),
                                             int(args.get("end_hour", 22) or 22))
        if action == "whitelist":
            return call_manager.add_whitelist(number)
        if action == "blacklist":
            return call_manager.add_blacklist(number)
        return call_manager.status()

    def _set_wallpaper(self, args: dict) -> str:
        action = str(args.get("action", "change")).lower().strip()
        if action == "rotate_on":
            return wallpaper_manager.enable_rotation(float(args.get("hours", 1) or 1))
        if action == "rotate_off":
            return wallpaper_manager.disable_rotation()
        query = str(args.get("query") or "").strip()
        if not query:
            return "What should the wallpaper look like?"
        return wallpaper_manager.apply(query)

    def _python_eval(self, args: dict) -> str:
        from core.mind.safe_python import run_python
        code = str(args.get("code") or "")
        if not code.strip():
            return "I need a program to run."
        timeout = max(1, min(int(args.get("timeout", 10) or 10), 30))
        result = run_python(code, timeout=timeout)
        if result.ok:
            return result.output or "The program ran but printed nothing."
        # A rejection is a policy decision and reads differently from a crash, so
        # the two are not flattened into one message.
        if result.rejected:
            self.ui.write_log(f"SANDBOX: rejected — {result.error}")
            return f"I will not run that: {result.error}"
        self.ui.write_log(f"SANDBOX: failed — {result.error[:200]}")
        return f"The program failed: {result.error}"

    def _games(self, args: dict) -> str:
        action = str(args.get("action", "play")).lower().strip()
        if action == "list":
            return game_launcher.list_games_text()
        return game_launcher.handle_command(f"play {args.get('name', '')}".strip())

    def plugin_say(self, instruction: str) -> None:
        """
        Thread-safe speech channel for plugins: lets a plugin ask JARVIS to
        say something short WHILE its run() is still executing (plugins block
        their executor thread, so they can't speak through the tool response
        until they finish). The instruction is injected into the Live session
        exactly like a proactive check-in; Gemini phrases it naturally in the
        user's language. Silently a no-op when no session is connected.
        """
        loop = getattr(self, "_loop", None)
        if not loop or not self.session:
            return

        async def _say():
            try:
                await self.session.send_client_content(
                    turns={"role": "user", "parts": [{"text": instruction}]},
                    turn_complete=True,
                )
            except Exception as e:
                print(f"[PluginSay] {e}")

        try:
            asyncio.run_coroutine_threadsafe(_say(), loop)
        except Exception as e:
            print(f"[PluginSay] {e}")

    # ── #2 focus-mode gate ───────────────────

    def _focus_active(self) -> bool:
        """True while the focus_mode plugin has DND active.

        Read straight from the plugin's state file rather than importing the
        plugin, so a machine without focus_mode simply returns False and the
        proactive loop is unchanged."""
        try:
            import json as _json
            from pathlib import Path as _P
            p = _P(__file__).resolve().parent / "memory" / "focus_state.json"
            return bool(_json.loads(p.read_text(encoding="utf-8")).get("active"))
        except Exception:
            return False
    # ── #16 plugin hot-reload watcher ─────────────────────────

    def _start_plugin_watcher(self) -> None:
        """Watch plugins/*.py and hot-reload any file that changes.

        Uses a plain mtime-polling daemon thread — no watchdog dependency, no
        re-scan cost (only the changed file is re-imported via the loader's
        reload_from_file, which reuses the same validate + collision rules as
        cold discovery). Edits to a plugin take effect on its next tool call
        without restarting MARK; a broken edit unloads the plugin and the
        error shows up in the Plugin Manager instead of crashing the run."""
        import threading

        plugins_dir = BASE_DIR / "plugins"
        registry    = self._plugin_registry
        mtimes: dict[str, float] = {
            str(p): p.stat().st_mtime for p in plugins_dir.glob("*.py")
        }

        def _poll():
            while True:
                time.sleep(2.0)
                try:
                    current = {str(p): p.stat().st_mtime for p in plugins_dir.glob("*.py")}
                except Exception:
                    continue
                changed = [path for path, m in current.items()
                           if mtimes.get(path) != m]
                # A deleted file leaves the old mtime; drop it from the table
                # so we don't re-trigger forever (the registry keeps its last
                # valid record — plugins dir is user-owned, not a live feed).
                for path in list(mtimes):
                    if path not in current:
                        del mtimes[path]
                for path in changed:
                    mtimes[path] = current[path]
                    try:
                        msg = registry.reload_from_file(Path(path))
                        if msg:
                            print(f"[Plugins] {msg}")
                            try:
                                self.ui.write_log(f"SYS: {msg}")
                            except Exception:
                                pass
                    except Exception as e:
                        print(f"[Plugins] hot reload error: {e}")

        threading.Thread(target=_poll, daemon=True,
                         name="plugin-hot-reload").start()

    # ── Auto-update check ────────────────────

    def _start_update_check(self) -> None:
        """Ask the release endpoint whether a newer build exists.

        Runs once per launch on a daemon thread, so a slow or unreachable
        server never delays startup. The result is only ever surfaced as a log
        line and a content-panel notice — the app is never modified, downloaded
        or restarted behind the user's back. Disabled by setting
        "update_check_enabled": false in api_keys.json, or by leaving
        UPDATE_MANIFEST_URL empty in core/version.py."""
        try:
            _cfg = json.loads(API_CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception:
            _cfg = {}

        enabled = bool(_cfg.get("update_check_enabled", True))
        url = (_cfg.get("update_manifest_url")
               or app_version.UPDATE_MANIFEST_URL or "").strip()
        if not enabled or not url:
            return
        def _report(info):
            try:
                if info.available:
                    self.ui.write_log(
                        f"SYS: Update available — {info.latest} "
                        f"(running {info.current})."
                    )
                    # Plain text only: the UI bridge escapes HTML, so markup here
                    # would render literally. Keep it human and unambiguous.
                    lines = [
                        f"A newer version is available: {info.latest}",
                        f"You are running: {info.current}",
                    ]
                    if info.notes:
                        lines += ["", "What's new:", info.notes]
                    if info.url:
                        lines += ["", f"Download: {info.url}"]
                    self.ui.show_content("Update Available", "\n".join(lines))
                elif info.error:
                    print(f"[Update] check skipped: {info.error}")
                else:
                    self.ui.write_log(
                        f"SYS: {app_version.APP_NAME} {info.current} is up to date."
                    )
            except Exception as e:
                print(f"[Update] report failed: {e}")

        app_version.check_for_update_async(_report, url=url, enabled=True)

    # ── #14 conversation replay (read-only) ──────────────────

    def _replay_session(self, session_id: str = "", from_turn: int = 1) -> str:
        """Re-render a past session in the content panel. NO side effects.

        Reads from the persisted transcript log if transcript persistence is on
        (config: transcript_persistence). When it is off — the default, because
        the whole point of session resumption being RAM-only is that nothing is
        written — this replays the CURRENT in-memory session log instead, so
        'what did we just talk about' still answers."""
        try:
            from_turn = max(1, int(from_turn))
        except (TypeError, ValueError):
            from_turn = 1
        turns = list(self._session_log or [])
        source = "this session"
        if not turns and session_id:
            turns = self._load_persisted_session(session_id)
            source = f"session {session_id}"
        if not turns:
            # Try the most recent persisted transcript, if any exist.
            turns = self._load_persisted_session("")
            source = "the most recent saved session"

        if not turns:
            return ("I don't have a transcript to replay — this session is still the "
                    "current one and nothing has been saved yet.")

        window = turns[from_turn - 1:]
        body = "\n".join(f"{i + from_turn}. {t}" for i, t in enumerate(window))
        try:
            self.ui.show_content(f"↩ REPLAY — {source}", body[:8000])
        except Exception:
            pass
        return f"Here's a read-only replay of {source} ({len(window)} turn(s))."

    def _load_persisted_session(self, session_id: str) -> list:
        try:
            from memory.memory_manager import load_session_transcript
            return load_session_transcript(session_id)
        except Exception:
            return []

    # ── #13 permission management ────────────────────────────

    def _list_permissions(self) -> str:
        data = tool_permissions.all_profiles()
        tools = data.get("tools") or {}
        default = data.get("default", "auto")
        if not tools:
            return (f"Every tool is on the default profile ('{default}') — the assistant "
                    "runs reversible actions and asks before irreversible ones. "
                    "You can set a specific tool to 'confirm' or 'deny' if you want.")
        lines = [f"• {k}: {v}" for k, v in sorted(tools.items())]
        return f"Default: {default}. Overrides:\n" + "\n".join(lines)

    def _set_permission(self, tool: str, profile: str) -> str:
        tool = (tool or "").strip()
        profile = (profile or "").strip().lower()
        if not tool:
            return "Which tool should I change?"
        if profile not in ("auto", "confirm", "deny"):
            return "Profile must be 'auto', 'confirm', or 'deny'."
        try:
            from memory.config_manager import load_api_keys
            import json as _json
            from memory.config_manager import CONFIG_FILE, ensure_config_dir
            ensure_config_dir()
            data = load_api_keys() or {}
            table = data.get("tool_permissions")
            if not isinstance(table, dict):
                table = {}
            table[tool] = profile
            data["tool_permissions"] = table
            CONFIG_FILE.write_text(_json.dumps(data, indent=4), encoding="utf-8")
            tool_permissions.load_from_config(data)
        except Exception as e:
            return f"Could not save the permission: {e}"
        self.ui.write_log(f"SYS: '{tool}' permission set to {profile}.")
        return f"'{tool}' is now '{profile}'."

    def request_reconnect(self, keep_context: bool = True, reason: str = ""):
        """Thread-safe: ask the run loop to tear down and rebuild the Live
        session. Called from the Qt thread. No-op until the async loop and
        reconnect event exist.

        `keep_context=False` drops the resumption handle so the new session
        starts empty — only for changes the server cannot apply to a resumed
        session."""
        loop = getattr(self, "_loop", None)
        ev   = self._reconnect_event
        self._reconnect_keep   = keep_context
        self._reconnect_reason = reason
        if loop and ev is not None:
            loop.call_soon_threadsafe(ev.set)

    def _on_voice_change(self):
        """Voice picker applied.

        The voice is baked into the session at connect time, so a rebuild is
        required. It is rebuilt WITHOUT the resumption handle on purpose:
        resuming restores the server's own session state, and the safe reading
        is that it restores the voice with it — which would make the picker
        appear to do nothing. Losing context here is acceptable because changing
        voice is a deliberate, rare act; losing it on a dropped packet was not."""
        self.request_reconnect(keep_context=False, reason="new voice")

    def _on_audio_device_change(self):
        """Microphone or speaker changed. Both streams are opened inside the
        session TaskGroup, so they can only be re-opened by rebuilding it —
        but the conversation is kept, which is the whole reason resumption
        landed before this feature did."""
        self.request_reconnect(keep_context=True, reason="audio device")

    async def _watch_reconnect(self):
        """Session-scoped task: when a voluntary reconnect is requested, raise a
        signal that unwinds the TaskGroup so the run loop rebuilds the session."""
        assert self._reconnect_event is not None
        await self._reconnect_event.wait()
        self._reconnect_event.clear()
        keep   = self._reconnect_keep
        reason = getattr(self, "_reconnect_reason", "") or "settings"
        self.ui.write_log(
            f"SYS: Applying {reason} — reconnecting"
            + ("..." if keep else " (starting a fresh conversation)...")
        )
        raise _ReconnectSignal(keep_context=keep)

    def _make_remote_key(self):
        """Called from Qt main thread when user presses Remote Control."""
        if self._dashboard is None:
            self.ui.write_log(
                "SYS: Dashboard unavailable. "
                "Run: pip install fastapi \"uvicorn[standard]\" cryptography"
            )
            return None
        key    = self._dashboard.new_key()
        url    = self._dashboard.get_url()
        manual = self._dashboard.get_manual_url()
        # 5-tuple: (url, key, auto_login_url, manual_address, ttl_secs). The TTL is
        # passed through so the HUD can show the key counting down instead of
        # letting the user scan a code that has already expired.
        return url, key, f"{url}/auto-login?key={key}", manual, self._dashboard.key_ttl_secs()

    def _on_text_command(self, text: str):
        text = re.sub(r"\s+", " ", (text or "")).strip()
        if not text:
            return
        if is_goodbye_request(text):
            self._request_goodbye()
            return
        # Local feature router runs FIRST and offline. Deterministic phrases
        # (auto-reply, wallpaper, games) answer instantly without a model round
        # trip, and without depending on network or quota. Anything it does not
        # recognise falls through unchanged to the conversational model.
        try:
            handled = command_router.route(text)
            if handled:
                self.ui.write_log(f"Neo: {handled}")
                self.speak(handled)
                return
        except Exception as _route_err:
            print(f"[Router] {_route_err}")

        #19 — local fallback. When there is no Live session (quota, outage, no
        # network), a typed/spoken command still works IF a local model server
        # is up: it emits the same tool-call JSON, we dispatch it, and speak the
        # result. Voice quality drops; function does not. Entirely optional —
        # with no local model this branch is never taken and behaviour is
        # exactly as before.
        if not self._loop or not self.session:
            if not self._try_local_fallback(text):
                # Neither Live nor a local model answered. Hold the command for
                # the next successful connect rather than dropping it silently.
                self._pending_text    = text
                self._pending_text_at = time.monotonic()
                self.ui.write_log(
                    "SYS: AI is offline; request queued for the next connection."
                )
                self._speak_local(
                    "I heard you, but I can't reach an AI model right now. "
                    "I'll retry your request when I reconnect."
                )
            return
        future = asyncio.run_coroutine_threadsafe(
            self.session.send_client_content(
                turns={"role": "user", "parts": [{"text": text}]},
                turn_complete=True
            ),
            self._loop
        )
        future.add_done_callback(lambda result: self._text_command_failed(result, text))

    def _text_command_failed(self, future, text: str) -> None:
        try:
            future.result()
        except Exception as exc:
            self.ui.write_log(f"ERR: AI request failed; trying offline model: {exc}")
            if not self._try_local_fallback(text):
                self._speak_local(
                    "I could not reach the AI service. Please check the connection or model settings."
                )

    def _request_goodbye(self, *, tool_reply_pending: bool = False) -> None:
        """Close cleanly after a short spoken goodbye; safe from UI/tool threads."""
        if self._shutdown_requested:
            return
        self._shutdown_requested = True
        self.ui.write_log("SYS: Goodbye requested; closing Neo.")
        loop = self._loop
        if loop is None or not loop.is_running():
            self.ui.write_log(f"{self._asst_name}: Goodbye.")
            self.ui.request_close()
            return
        try:
            if tool_reply_pending and self._turn_done_event:
                self._turn_done_event.clear()
            future = asyncio.run_coroutine_threadsafe(
                self._shutdown_after_goodbye(tool_reply_pending=tool_reply_pending),
                loop,
            )
            future.add_done_callback(self._log_shutdown_error)
        except RuntimeError as e:
            self.ui.write_log(f"ERR: Could not schedule shutdown: {e}")
            self.ui.request_close()

    def _log_shutdown_error(self, future) -> None:
        try:
            future.result()
        except Exception as e:
            self.ui.write_log(f"ERR: Graceful shutdown failed: {e}")
            self.ui.request_close()

    async def _shutdown_after_goodbye(self, *, tool_reply_pending: bool = False) -> None:
        """Speak a final goodbye, let audio drain, then stop and close normally."""
        if self.session:
            try:
                if tool_reply_pending:
                    await asyncio.sleep(0.1)
                else:
                    if self._turn_done_event:
                        self._turn_done_event.clear()
                    await self.session.send_client_content(
                        turns={"role": "user", "parts": [{
                            "text": (
                                "The user is ending this conversation. Say a brief, "
                                "natural goodbye in the user's language, then stop."
                            )
                        }]},
                        turn_complete=True,
                    )
                if self._turn_done_event:
                    await asyncio.wait_for(self._turn_done_event.wait(), timeout=8)

                audio_queue = self.audio_in_queue
                deadline = asyncio.get_running_loop().time() + 10
                while audio_queue is not None and asyncio.get_running_loop().time() < deadline:
                    with self._speaking_lock:
                        speaking = self._is_speaking
                    if audio_queue.empty() and not speaking:
                        break
                    await asyncio.sleep(0.1)
            except asyncio.TimeoutError:
                self.ui.write_log("SYS: Goodbye audio timed out; closing JARVIS.")
            except Exception as e:
                self.ui.write_log(f"SYS: Goodbye audio unavailable; closing JARVIS: {e}")

        if self._reconnect_event is not None:
            self._reconnect_event.set()
        self.ui.request_close()
    def _try_local_fallback(self, text: str) -> bool:
        """Route a text command through a local model when Live is down (#19).

        Returns True when the local model took the command. The caller needs to
        know: a False here is the ONLY case where the text gets queued for
        replay, and queueing something the fallback already answered would fire
        the same command twice.
        """
        try:
            from core import local_fallback
        except Exception:
            return False
        self.ui.write_log("SYS: Checking the offline Ollama model...")
        self.ui.set_state("THINKING")
        self._speak_local("One moment, I'm checking my offline model.")

        def _worker():
            try:
                if not local_fallback.is_available():
                    self._pending_text = text
                    self._pending_text_at = time.monotonic()
                    self.ui.write_log(
                        "SYS: No local Ollama model is ready; request queued for reconnection."
                    )
                    self._speak_local(
                        "I heard you, but Ollama isn't ready and no cloud model is "
                        "connected. I'll retry when I reconnect."
                    )
                    return
                tool_decls = list(TOOL_DECLARATIONS) + self._plugin_registry.get_tool_declarations()
                reply = local_fallback.complete_with_tools(text, tool_decls)
                if reply.get("type") == "tool_call":
                    out = self._dispatch_sync(reply.get("name", ""), reply.get("args") or {})
                    self.speak(local_fallback.format_result_for_speech(
                        reply.get("name", ""), out))
                elif reply.get("type") == "text" and reply.get("text"):
                    self.ui.write_log(f"Neo: {reply['text']}")
                    self.speak(reply["text"])
                else:
                    self.ui.write_log("ERR: Offline model returned an empty reply.")
                    self._speak_local("I heard you, but the offline model returned no answer.")
            except Exception as exc:
                self.ui.write_log(f"ERR: Offline model failed: {exc}")
                self._speak_local("I heard you, but the offline model failed to respond.")

        threading.Thread(target=_worker, daemon=True, name="local-fallback").start()
        # The check and any Ollama startup happen off the UI/audio thread.
        return True
    def _replay_pending_text(self) -> None:
        """Re-send a command that arrived while Live was down, once it is back.

        MUST be called from inside the connect() async-with block, after
        self.session is bound, NOT from the outer while-loop where the session is
        None and sending raises. Announced unconditionally: a silent replay is
        indistinguishable from the assistant ignoring the request, and the log
        line costs nothing next to the could-not-restore line the user may have
        just read.
        """
        if not self._pending_text:
            return
        queued                = self._pending_text
        self._pending_text    = None
        _queued_at            = self._pending_text_at
        self._pending_text_at = 0.0
        if (time.monotonic() - _queued_at) >= _PENDING_TEXT_TTL:
            # Too stale to be worth answering — say so rather than dropping it
            # silently on the floor.
            self.ui.write_log("SYS: Reconnected — your last message was too old to resend.")
            return
        self.ui.write_log("SYS: Reconnected — resending your last message.")
        asyncio.run_coroutine_threadsafe(
            self.session.send_client_content(
                turns={"role": "user", "parts": [{"text": queued}]},
                turn_complete=True,
            ),
            self._loop,
        )

    def set_speaking(self, value: bool):
        with self._speaking_lock:
            self._is_speaking = value
        if value:
            self.ui.set_state("SPEAKING")
        elif not self.ui.muted:
            self.ui.set_state("LISTENING")

    def interrupt(self) -> None:
        """Stop JARVIS mid-speech: drain queued audio and open mic immediately."""
        self._interrupted = True
        speaker = self._speaker_stream
        if speaker is not None:
            try:
                speaker.abort()
            except Exception:
                try:
                    speaker.stop()
                except Exception:
                    pass
        q = self.audio_in_queue
        if q:
            drained = 0
            while True:
                try:
                    q.get_nowait()
                    drained += 1
                except Exception:
                    break
            if drained:
                print(f"[JARVIS] ✋ Interrupted — {drained} audio chunks discarded")
        self.set_speaking(False)
        if self._turn_done_event:
            self._turn_done_event.clear()
        self.ui.write_log("SYS: Interrupted — listening...")

    def speak(self, text: str):
        text = str(text or "").strip()
        if not text:
            return
        if self._loop and self._loop.is_running() and self.session:
            try:
                future = asyncio.run_coroutine_threadsafe(
                    self.session.send_client_content(
                        turns={"role": "user", "parts": [{"text": text}]},
                        turn_complete=True
                    ),
                    self._loop
                )
                future.add_done_callback(
                    lambda result: self._live_speech_failed(result, text))
                return
            except RuntimeError:
                pass

        # Offline model replies have no Gemini audio session to speak them.
        # Windows SAPI is local and keeps this work off the UI/audio loop.
        self._speak_local(text)

    def _live_speech_failed(self, future, text: str) -> None:
        try:
            future.result()
        except Exception as exc:
            self.ui.write_log(f"SYS: Cloud speech send failed; using offline voice: {exc}")
            self._speak_local(text)

    def _speak_local(self, text: str) -> None:
        def _speak_offline():
            self.set_speaking(True)
            try:
                with self._offline_tts_lock:
                    import pyttsx3
                    engine = pyttsx3.init()
                    engine.say(text[:1800])
                    engine.runAndWait()
                    engine.stop()
            except Exception as exc:
                self.ui.write_log(f"ERR: Offline voice output failed: {exc}")
                try:
                    self.ui.speak_local(text[:1800])
                except Exception as fallback_exc:
                    self.ui.write_log(
                        f"ERR: Local speech fallback failed: {type(fallback_exc).__name__}"
                    )
            finally:
                self.set_speaking(False)

        threading.Thread(target=_speak_offline, daemon=True,
                         name="jarvis-offline-speech").start()

    def speak_error(self, tool_name: str, error: str):
        short = str(error)[:120]
        self.ui.write_log(f"ERR: {tool_name} — {short}")
        self.speak(f"Sir, {tool_name} encountered an error. {short}")

    def _build_config(self) -> types.LiveConnectConfig:
        from datetime import datetime

        # Load customization from config
        try:
            _cfg = json.loads(open(API_CONFIG_PATH, encoding="utf-8").read())
            self._asst_name = "Neo"
            _user_name = (_cfg.get("user_name") or "").strip()
        except Exception:
            self._asst_name = "Neo"
            _user_name = ""

        memory     = load_memory()
        mem_str    = format_memory_for_prompt(memory)
        sys_prompt = _load_system_prompt()

        now      = datetime.now()
        time_str = now.strftime("%A, %B %d, %Y — %I:%M %p")
        time_ctx = (
            f"[CURRENT DATE & TIME]\n"
            f"Right now it is: {time_str}\n"
            f"Use this to calculate exact times for reminders.\n\n"
        )

        # Identity injection — overrides any hardcoded name in prompt.txt
        _addr = (f"ADDRESS: Always call the user '{_user_name}'."
                 if _user_name
                 else "ADDRESS: Address the user with the ordinary respectful form "
                      "for a superior in the language you are currently speaking — "
                      "\"sir\" in English, its everyday equivalent in any other "
                      "language. Never an archaic or aristocratic form, and never "
                      "the form from a different language than the one you are "
                      "speaking in this sentence.")
        identity_ctx = (
            f"[IDENTITY]\n"
            f"Your name is {self._asst_name}. "
            f"Always refer to yourself as {self._asst_name}.\n"
            f"{_addr}\n\n"
        )

        parts = [time_ctx, identity_ctx]

        # The attached function schemas are the live source of truth; add the
        # currently enabled plugin names so Neo can explain what is available.
        try:
            enabled_plugins = [str(item["name"]) for item in self._plugin_registry.list_for_ui()
                               if item.get("valid") and item.get("enabled")]
            controller = getattr(self.ui, "_launcher_controller", None)
            adapter = getattr(controller, "gestures", None)
            gesture_state = ("available" if adapter and adapter.availability()[0]
                             else "unavailable or missing optional dependencies")
            parts.append(
                "[LIVE CAPABILITY REGISTRY]\n"
                "Use only function tools attached to this session and enabled plugins listed below. "
                "Each tool description explains how to use it; check its result before claiming success. "
                f"Enabled plugins: {', '.join(enabled_plugins) or 'none'}.\n"
                f"Hand gestures: {gesture_state}. To open the control panel, call open_panel with view='gestures'. "
                "The camera is opt-in: the user must approve it in the panel; use the same panel to stop it. "
                "Do not claim hand tracking is active unless its status confirms it.\n"
            )
        except Exception:
            # Tool schemas remain authoritative even if optional UI status fails.
            pass

        # SOUL.md — the user's own standing instructions. Read from disk on every
        # connect so editing the file takes effect on the next session with no
        # restart. It sits AFTER identity (so a name change in config still wins)
        # and BEFORE memory and skills, because it is the frame those two are read
        # through: "how I want things done" should colour "what you know" rather
        # than the other way round. Missing file is normal and silent.
        try:
            _soul = (BASE_DIR / "SOUL.md").read_text(encoding="utf-8").strip()
            if _soul:
                parts.append("[YOUR OPERATING INSTRUCTIONS — SOUL.md]\n" + _soul + "\n")
        except Exception:
            pass

        if mem_str:
            parts.append(mem_str)
        #10 — tutor mode. If the language_tutor plugin is active, fold a short
        # behavioural instruction into the system prompt so corrections happen in
        # normal conversation. Read from the plugin's state file, so this works
        # whether or not the plugin module is imported here.
        try:
            _tp = USER_DATA_DIR / "memory" / "tutor_state.json"
            _ts = json.loads(_tp.read_text(encoding="utf-8"))
            if _ts.get("active"):
                _lang = _ts.get("language", "")
                _lvl = _ts.get("level", "intermediate")
                parts.append(
                    f"[TUTOR MODE]\nThe user is practising {_lang} at {_lvl} level. When "
                    f"they write or speak {_lang}, gently correct mistakes inline — "
                    f"show the corrected version and a brief reason, then continue "
                    f"naturally. Keep corrections short. Track new words they use."
                )
        except Exception:
            pass
        # Studying Mode. If a study session exists on disk
        # (data/studying/sessions/), fold the tutor posture into the system
        # prompt: Socratic pacing, page citations, canvas use, check-in
        # grading. Read from disk so it works on a fresh session connect with
        # no plugin-module imports involved.
        try:
            from core.features.studying import tutor as _study_tutor
            _sess = _study_tutor.Session.latest()
            if _sess is not None:
                _doc = _sess.doc_id
                _diff = _sess.difficulty
                _gaps = ", ".join(
                    (g.get("topic") or g.get("chunk_id", ""))
                    for g in _sess.weak_spots(5)) or "none yet"
                parts.append(
                    "[STUDYING MODE — ACTIVE]\n"
                    "A study session exists (tool 'studying'). When the user asks "
                    "to teach, explain, revise or quiz from their material, call "
                    "the studying tool FIRST and follow its STUDY BRIEF exactly: "
                    "explain in short snippets (never a wall of text), cite page "
                    "numbers like [p. 84] on factual claims, and end with exactly "
                    "ONE check-in question, then grade their answer with "
                    "studying(action='grade'). Never state a fact about the "
                    "material the retrieved passages do not support. When a "
                    "concept is visual, draw it with studying(action='draw') and "
                    "step through it with studying(action='steps'). Save progress "
                    "with studying(action='save') at every topic shift, and export "
                    "flashcards with studying(action='cards') when asked. Current "
                    f"session: {_doc}, difficulty {_diff}/5. Weak areas: {_gaps}."
                )
        except Exception:
            pass
        parts.append(sys_prompt)

        # Learned procedures (skills/*.md). Appended here rather than written into
        # core/prompt.txt so that file stays static and diffable. Advisory only —
        # a skill steers the model toward tools it already has; it never grants a
        # new one. Budgeted and ranked by use count inside core/skills.py.
        try:
            from core.skills import format_skills_for_prompt
            _skills_block = format_skills_for_prompt()
            if _skills_block:
                parts.append(_skills_block)
        except Exception:
            pass

        cfg = dict(
            response_modalities=["AUDIO"],
            output_audio_transcription={},
            input_audio_transcription={},
            system_instruction="\n".join(parts),
            tools=[{"function_declarations": TOOL_DECLARATIONS + self._plugin_registry.get_tool_declarations()}],
            # Hand back the handle captured from the last session_resumption
            # update. `handle=None` is exactly the old behaviour (ask for
            # handles, start fresh), so the first connect of a run is unchanged.
            session_resumption=types.SessionResumptionConfig(
                handle=self._resume_handle
            ),
            # Sliding-window compression: session never dies from a full context
            # window — JARVIS can stay in one conversation for hours
            context_window_compression=types.ContextWindowCompressionConfig(
                sliding_window=types.SlidingWindow(),
            ),
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(
                        voice_name=get_voice()
                    )
                )
            ),
        )
        if self._enhanced_live:
            # Affective dialog: JARVIS hears tone/emotion and adapts its voice.
            # Proactive audio: JARVIS stays silent when speech isn't addressed
            # to it (background chatter, talking to someone else in the room).
            cfg["enable_affective_dialog"] = True
            cfg["proactivity"] = types.ProactivityConfig(proactive_audio=True)
        return types.LiveConnectConfig(**cfg)

    async def _execute_tool(self, fc) -> types.FunctionResponse:
        # The body of this method used to live here — 480 lines of `elif name ==`
        # arms, one per capability, which was the single largest block in this
        # file and the main reason main.py tripped the project's own
        # HUGE_FILE_LINES self-check. It now lives in core/tools_dispatch.py.
        #
        # The split is a pure move: same order, same guards, same results. The
        # session-scoped things the dispatcher needs (the UI, the plugin
        # registry, the vision cooldown flags, and the four _calls_auto_reply /
        # _set_wallpaper / _python_eval / _games helpers) are reached through
        # `self`, which is passed as the host — so nothing in that module has to
        # import main.py and there is no cycle.
        from core.tools_dispatch import execute_tool
        return await execute_tool(self, fc)

    def _execute_chat_tool(self, name: str, args: dict) -> str:
        """Run a manual-chat tool through the normal permission and confirm gates."""
        if self._loop is None or not self._loop.is_running():
            return "The assistant is not ready to run tools; nothing was done."
        from types import SimpleNamespace
        call = SimpleNamespace(id=f"manual-{time.time_ns()}", name=name, args=args)
        try:
            response = asyncio.run_coroutine_threadsafe(
                self._execute_tool(call), self._loop).result(timeout=300)
            data = getattr(response, "response", {})
            return str(data.get("result") or "Done.") if isinstance(data, dict) else str(data)
        except Exception as exc:
            return f"{name} could not complete: {exc}"

    async def _execute_tool_confirmed(self, fc) -> str:
        """Run a confirm-gated tool's work once the user pressed CONFIRM.

        Called by core/confirm.py off the Qt thread. Returns the spoken string.
        #11 — a progress_cb is passed so a long tool can stream to the content
        panel while it runs, instead of blocking silently until it finishes."""
        name = fc.name
        args = dict(fc.args or {})
        try:
            if self._plugin_registry.has(name):
                return self._plugin_registry.run(name, args, player=self.ui) or "Done."
            res = await self._dispatch_action(name, args, progress_cb=self.ui.show_content)
            return res
        except Exception as e:
            return f"'{name}' failed after confirmation: {e}"

    def _dispatch_sync(self, name: str, args: dict) -> str:
        """Synchronous dispatch used by macros and the local fallback.

        Reuses the same permission gate as _execute_tool so a macro step can never
        bypass a deny/confirm profile. Runs on a worker thread (it is handed to
        run_in_executor), so it must not touch asyncio."""
        try:
            profile = tool_permissions.profile_for(name)
            if profile == "deny":
                return f"'{name}' is not permitted on this device."
            if profile == "confirm":
                return (f"'{name}' needs your confirmation before I can run it — "
                        "ask me directly and I'll put the button on screen.")
        except Exception as exc:
            message = (
                f"Could not verify the permission for '{name}'; "
                "the action was not run."
            )
            print(f"[Permissions] check failed for {name}: {exc}")
            self.ui.write_log(f"SYS: {message}")
            return message
        cached = tool_cache.get(name, args)
        if cached is not None:
            return cached
        if self._plugin_registry.has(name):
            out = self._plugin_registry.run(name, args, player=self.ui) or "Done."
        else:
            out = self._dispatch_action_sync(name, args)
        tool_cache.put(name, args, out)
        return out
    def _dispatch_action_sync(self, name: str, args: dict) -> str:
        """Run a core action synchronously (worker-thread context)."""
        try:
            if name == "desktop_use":
                from core.features.computer_use.desktop import run as _desktop_run
                result = _desktop_run(
                    str(args.get("task") or ""), window_title=str(args.get("window") or ""))
                return result.get("message") if result.get("ok") else result.get("error", "Computer Use stopped safely.")
            if name == "control_vynex":
                from core.features.vynex import dispatch_tool
                return dispatch_tool(args if isinstance(args, dict) else {})
            if name == "open_panel":
                view = str(args.get("view") or "").strip().lower()
                if view in {"floating", "float", "floating ui", "floating console", "companion", "mini jarvis", "mini window", "floating window"}:
                    if getattr(self.ui, "_floating", None) is None:
                        return "The floating JARVIS companion is unavailable in this session."
                    self.ui.open_floating()
                    floating = getattr(self.ui, "_floating", None)
                    shown = bool(getattr(floating, "visible", False))
                    return ("Dynamic Island shown — drag it anywhere, click it to chat, Win+J hides it."
                            if shown else "Dynamic Island hidden — press Win+J to summon it.")
                if view in {"gesture", "gestures", "hand gesture", "hand gestures", "gesture mode"}:
                    island = getattr(self.ui, "_floating", None)
                    if island is None:
                        return "The hand-gesture panel is unavailable in this session."
                    island.open_panel("gestures")
                    return "Opened hand gestures. Use its button to enable the camera; Neo asks before turning it on."
                ALIASES = {
                    "system status": "monitor", "status": "monitor", "monitor": "monitor",
                    "earthquake": "quakes", "earthquakes": "quakes",
                    "globe": "quakes", "the globe": "quakes", "3d earth": "quakes",
                    "earth": "quakes", "world": "quakes", "satellite": "quakes",
                    "weather": "weather", "forecast": "weather", "climate": "weather",
                    "disk map": "diskmap", "disk": "diskmap", "storage": "diskmap",
                }
                view = ALIASES.get(view, view)
                self.ui.show_panel(view)
                return f"Opened the {view} panel."
            if name == "net_radar":
                from actions.net_radar import run as _nr_run
                return _nr_run(args, player=self.ui) or "Done."
            if name == "disk_map":
                from actions.disk_map import run as _dm_run
                return _dm_run(args, player=self.ui) or "Done."
            if name == "weather_report":
                return weather_action(parameters=args, player=self.ui) or "Done."
            if name == "open_app":
                return open_app(parameters=args, response=None, player=self.ui) or "Done."
            if name == "file_controller":
                return file_controller(parameters=args, player=self.ui) or "Done."
            if name == "web_search":
                return web_search_action(parameters=args, player=self.ui) or "Done."
            if name == "computer_settings":
                return computer_settings(parameters=args, response=None, player=self.ui) or "Done."
            if name == "identify_component":
                return identify_component(parameters=args, response=None, player=self.ui) or "Done."
            if name == "draw_schematic":
                return draw_schematic(parameters=args, response=None, player=self.ui) or "Done."
            if name == "python_check":
                return check_py(parameters=args, response=None, player=self.ui) or "Done."
            if name == "system_status":
                return str(get_system_status())
            if name == "calendar_manager" or name == "pomodoro":
                return self._plugin_registry.run(name, args, player=self.ui) or "Done."
        except Exception as e:
            return f"{name} failed: {e}"
        return f"'{name}' is not available to macros yet."

    # ---------- selfcheck (self-inspection / guarded self-repair) ----------
    def _run_selfcheck(self, name: str, args: dict) -> str:
        # Read-only tools (scan, list, preview) are safe in any context. The two
        # that touch disk (stage writes to staging, apply writes source) are
        # routed through the same permission gate as everything else before
        # reaching here, and selfcheck_apply sits in
        # core/permissions.ALWAYS_CONFIRM, so the model can never self-approve a
        # source rewrite. (This header is a plain comment rather than a docstring
        # on purpose: a triple-quote written inside the file once got mangled on
        # save, which is one of the bugs this module exists to catch.)
        try:
            from core.selfcheck import (
                detector, diagnosis, fixer, applier, rollback, repair,
            )
            if name == "selfcheck_scan":
                # do_import=True: this is an explicit request from the user, and
                # the import pass is what catches a module that fails to import.
                # It costs ~75s here because it loads PyQt6/QtWebEngine via
                # ui.py; the background mind scan deliberately uses the fast
                # path instead (see detector.detect's default).
                rep = detector.detect(do_import=True)
                plans = diagnosis.diagnose(rep)
                critical = [p for p in plans if p.finding.severity == "critical"]
                high = [p for p in plans if p.finding.severity == "high"]
                medium = [p for p in plans if p.finding.severity == "medium"]
                advisory = [p for p in plans if p.finding.severity == "low"]
                lines = [
                    f"Scanned {rep.files_scanned} files, {rep.total_lines:,} lines.",
                    f"Critical errors: {len(critical)}   High: {len(high)}   "
                    f"Medium: {len(medium)}   Advisory notes: {len(advisory)}",
                ]
                if any(p.strategy == "auto_safe" for p in plans):
                    lines.append(
                        "Deterministic fixes can be staged with selfcheck_repair; "
                        "source remains unchanged until you approve them."
                    )
                for p in critical[:12]:
                    f = p.finding
                    lines.append(f"  [CRITICAL] {f.path}:{f.line} - {f.message}  ({p.strategy})")
                for p in high[:12]:
                    f = p.finding
                    lines.append(f"  [HIGH]     {f.path}:{f.line} - {f.message}")
                return "\n".join(lines)

            if name == "selfcheck_repair":
                rep, plans, staged, skipped = repair.scan_and_stage_safe_repairs()
                lines = [
                    f"Checked {rep.files_scanned} Python files; "
                    f"found {len(rep.findings)} issue(s).",
                    f"Staged {len(staged)} deterministic repair(s). "
                    "No source files were changed.",
                ]
                for prop in staged:
                    lines.append(
                        f"  {prop.id}  {prop.path} - {prop.reason}; "
                        "preview it, then approve selfcheck_apply to write it."
                    )
                manual = [
                    p.finding for p in plans
                    if p.strategy != "auto_safe"
                    and p.finding.severity in ("critical", "high")
                ]
                if manual:
                    lines.append(
                        f"{len(manual)} critical/high issue(s) need diagnosis "
                        "or a reviewed patch; nothing was auto-applied."
                    )
                    for finding in manual[:12]:
                        lines.append(
                            f"  [{finding.severity.upper()}] "
                            f"{finding.path}:{finding.line} - {finding.message}"
                        )
                for message in skipped[:5]:
                    lines.append(f"  Could not stage repair: {message}")
                return "\n".join(lines)

            if name == "selfcheck_list":
                props = fixer.list_proposals()
                snaps = rollback.list_snapshots()
                out = [f"Proposals awaiting approval: {len(props)}"]
                for p in props:
                    out.append(f"  {p.id}  {p.kind}  {p.path}  ({p.reason})")
                out.append(f"Snapshots available to restore: {len(snaps)}")
                for snap, target in snaps[:10]:
                    out.append(f"  {snap.name}  ->  {target}")
                return "\n".join(out)

            if name == "selfcheck_stage":
                kind = str(args.get("proposal_kind", "")).strip()
                rel = str(args.get("path", "")).strip()
                if kind != "syntax_docstring_quote":
                    return f"Unsupported proposal_kind '{kind}'. Only 'syntax_docstring_quote' is auto-staged."
                target = (detector.ROOT / rel) if rel else None
                if target is None or not target.exists():
                    return f"No such file: {rel}"
                try:
                    prop = fixer.stage_syntax_quote_fix(target, target.read_text(encoding="utf-8"))
                except ValueError as e:
                    return f"Cannot stage a fix: {e}"
                out = fixer.write_proposal(prop)
                return (f"Staged {prop.id} for {prop.path}. "
                        f"Source is unchanged. Ask me to preview {prop.id} and then "
                        f"confirm to apply.")

            if name == "selfcheck_preview":
                pid = str(args.get("proposal_id", "")).strip()
                ok, out = applier.preview_proposal(pid)
                return out if ok else f"Could not preview: {out}"

            if name == "selfcheck_apply":
                pid = str(args.get("proposal_id", "")).strip()
                ok, msg = applier.apply_proposal(pid)
                return msg
            if name == "selfcheck_rollback":
                snap = str(args.get("snapshot", "")).strip()
                if not snap:
                    snaps = rollback.list_snapshots()
                    if not snaps:
                        return "There are no snapshots to restore."
                    snap = snaps[0][0].name
                ok, msg = rollback.restore(snap)
                return msg
        except Exception as e:
            return f"selfcheck {name} failed: {e}"
        return f"'{name}' is not available."

    async def _dispatch_action(self, name: str, args: dict, progress_cb=None) -> str:
        """Async core-action dispatch (used by the confirmed path)."""
        loop = asyncio.get_event_loop()
        if name == "send_message":
            return await loop.run_in_executor(None, lambda: send_message(
                parameters=args, response=None, player=self.ui, session_memory=None)) or "Done."
        if name == "file_controller":
            return await loop.run_in_executor(None, lambda: file_controller(
                parameters=args, player=self.ui)) or "Done."
        if name == "computer_settings":
            return await loop.run_in_executor(None, lambda: computer_settings(
                parameters=args, response=None, player=self.ui)) or "Done."
        if name == "dev_agent":
            #11 — stream progress into the content panel while it works.
            return await loop.run_in_executor(None, lambda: dev_agent(
                parameters=args, player=self.ui, speak=self.speak,
                progress_cb=progress_cb)) or "Done."
        if name == "opencode_run":
            from actions.opencode_bridge import opencode_run
            return await loop.run_in_executor(
                None, lambda: opencode_run(parameters=args, player=self.ui)
            ) or "OpenCode returned no result."
        if name.startswith("selfcheck_"):
            # Filesystem-touching, so run off the event loop like the others.
            return await loop.run_in_executor(
                None, lambda: self._run_selfcheck(name, args))
        return self._dispatch_action_sync(name, args)

    # ── audio pipeline ──────────────────────────────────────────────────────────
    # These four used to be ~390 lines of body right here. They now live in
    # core/audio_pipeline.py as free functions taking this session as their
    # host, which is what brought main.py back under the project's own
    # HUGE_FILE_LINES self-check. The move is verbatim — same ordering, same
    # gates, same slicing — so the audio behaviour is unchanged.

    async def _send_realtime(self):
        from core.audio_pipeline import send_realtime
        await send_realtime(self)

    async def _listen_audio(self):
        from core.audio_pipeline import listen_audio
        await listen_audio(self)

    async def _receive_audio(self):
        from core.audio_pipeline import receive_audio
        await receive_audio(self)

    async def _play_audio(self):
        from core.audio_pipeline import play_audio
        await play_audio(self)

    # ── Morning briefing ────────────────────────────────────────────────────────


    # ── Morning briefing ────────────────────────────────────────────────────────

    async def _send_startup_briefing(self) -> None:
        """
        Two-phase briefing optimized for speed:
          Phase 1 -- instant greeting (no tools) -> speech starts in under 1s
          Phase 2 -- news pre-fetched in a background thread while Phase 1 plays,
                    delivered as ready text (no Gemini tool-call round-trip) and
                    shown on the UI content panel. Waits for turn_complete event
                    instead of a fixed sleep so there is no unnecessary gap.
        """
        memory   = load_memory()
        identity = memory.get("identity", {})

        def _val(k: str) -> str:
            e = identity.get(k, {})
            return (e.get("value", "") if isinstance(e, dict) else str(e)).strip()

        lang = _val("language")
        name = _val("name")
        time_str = datetime.now().strftime("%H:%M")

        # Start fetching news immediately — runs in parallel while phase 1 plays
        loop = asyncio.get_event_loop()
        news_future = loop.run_in_executor(None, _fetch_news_sync, "top world news today")

        await asyncio.sleep(0.3)
        if not self.session:
            return

        # ── Phase 1: instant greeting ─────────────────────────────────────────
        # The briefing fires before the user has said anything, so the
        # remembered language is the only signal there is. It is a starting
        # point, not a setting: the moment they reply, their language wins.
        lang_clause = (f" Speak this greeting in {lang}, then follow the "
                       f"user's own language from their first reply onward."
                       if lang else "")
        name_clause = f" Address the user as {name}." if name else ""

        # Inject last session context if available — pop removes it so it's never repeated
        last = await asyncio.to_thread(pop_last_session)
        session_clause = ""
        if last:
            try:
                _delta = (datetime.now() - datetime.strptime(last["date"], "%Y-%m-%d")).days
                _when  = "earlier today" if _delta == 0 else ("yesterday" if _delta == 1 else f"{_delta} days ago")
            except Exception:
                _when = "last time"
            session_clause = (
                f" Also briefly and naturally mention that {_when}: {last['summary']}"
            )

        p1 = (
            f"Greet the user warmly, mention it is {time_str}, and say you are fetching today's news now.{session_clause} "
            f"Keep it to 2 short sentences max. Do not call any tools.{lang_clause}{name_clause}"
        )

        # Clear the turn-done event so we can wait for Phase 1 to finish
        if self._turn_done_event:
            self._turn_done_event.clear()

        await self.session.send_client_content(
            turns={"role": "user", "parts": [{"text": p1}]},
            turn_complete=True,
        )
        self.ui.write_log("SYS: Briefing phase 1 (greeting) sent.")

        # ── Phase 2: fire as soon as Phase 1 audio is done ───────────────────
        async def _deliver_news():
            try:
                lang_str = (f" Speak in {lang} unless the user has since "
                            f"spoken another language, in which case use theirs."
                            if lang else "")

                # Wait for news fetch (already running) and Phase 1 turn-complete
                # in parallel — whichever takes longer determines the wait time
                news_done   = asyncio.wrap_future(news_future)
                turn_waited = False
                if self._turn_done_event:
                    try:
                        await asyncio.wait_for(self._turn_done_event.wait(), timeout=6.0)
                        turn_waited = True
                    except asyncio.TimeoutError:
                        pass

                # Extra buffer: turn_complete fires when Gemini finishes *generating*
                # Phase 1, but audio may still be playing.  Waiting a beat here
                # prevents Phase 2 audio from arriving while Phase 1 is mid-sentence
                # (which sounds like a "repeated first response" to the user).
                if turn_waited:
                    await asyncio.sleep(0.8)
                else:
                    await asyncio.sleep(1.0)

                try:
                    news_text = await asyncio.wait_for(news_done, timeout=8.0)
                except Exception as e:
                    self.ui.write_log(f"SYS: News fetch timed out/failed: {e!r}")
                    news_text = ""

                if not self.session:
                    return

                failed = (not news_text) or news_text.startswith(
                    ("No news found", "Search failed", "Please provide")
                )
                if not failed:
                    # Show on UI content panel immediately
                    self.ui.show_content("NEWS — top world news today", news_text)

                    p2 = (
                        f"[BRIEFING] Here are today's top news headlines:\n{news_text}\n\n"
                        "Pick ONE headline, summarise it in one sentence, then say the full list "
                        f"is displayed on screen. Do not call any tools.{lang_str}"
                    )
                else:
                    self.ui.write_log(
                        f"SYS: News unavailable — backend returned: {news_text[:120]!r}"
                    )
                    p2 = (
                        "News headlines could not be fetched right now. "
                        f"Let the user know briefly.{lang_str}"
                    )

                await self.session.send_client_content(
                    turns={"role": "user", "parts": [{"text": p2}]},
                    turn_complete=True,
                )
                self.ui.write_log("SYS: Briefing phase 2 (news) sent.")
            except Exception as e:
                print(f"[Briefing] Phase 2 error: {e}")
                self.ui.write_log(f"SYS: Briefing phase 2 failed: {e}")

        asyncio.create_task(_deliver_news())

    # ── Session memory ──────────────────────────────────────────────────────────

    async def _save_session_summary(self) -> None:
        """Summarise the current session in 1-2 sentences and save to long_term.json."""
        log = self._session_log
        if len(log) < 3:          # need at least one exchange to be worth saving
            return
        memory = load_memory()
        lang_entry = memory.get("identity", {}).get("language", {})
        lang = (lang_entry.get("value", "") if isinstance(lang_entry, dict) else str(lang_entry)).strip()
        lang = lang or "English"

        convo = "\n".join(log[-40:])   # cap at last 40 turns to stay within token budget
        prompt = (
            f"Summarize this conversation in 1-2 sentences in {lang}. "
            "Focus on what the user accomplished or discussed. "
            "Output ONLY the summary text, nothing else:\n\n" + convo
        )
        client = None
        try:
            from google import genai as _genai
            client = _genai.Client(api_key=_get_api_key())
            chat = client.chats.create(model="gemini-flash-latest")
            resp = None
            last_error = None
            for attempt in range(3):
                try:
                    resp = await asyncio.to_thread(chat.send_message, prompt)
                    break
                except Exception as error:
                    last_error = error
                    text = str(error).lower()
                    transient = any(marker in text for marker in (
                        "503", "unavailable", "temporarily", "high demand",
                        "timeout", "connection",
                    ))
                    if not transient or attempt == 2:
                        raise
                    # Gemini capacity spikes are transient; use increasing delays
                    # rather than immediately repeating the same request.
                    await asyncio.sleep(2.0 * (attempt + 1))
            if resp is None and last_error is not None:
                raise last_error
            summary = (resp.text or "").strip()
            if summary:
                save_session_summary(summary, lang)
                self._session_log = []
        except Exception as e:
            print(f"[Memory] ⚠️ Session summary failed: {e}")
        finally:
            if client is not None:
                try:
                    close = getattr(client, "close", None)
                    if callable(close):
                        close()
                except Exception:
                    pass

    # ── System monitor ────────────────────────────────────────────────────

    async def _pump_task_speech(self) -> None:
        """Deliver background-task notifications while the session is live.

        Two channels:
          * speech: queued lines from core.tasks are sent into the Live
            session as an instruction to announce them, so JARVIS can be
            mid-conversation and still interject "the disk scan is done".
            Delivered only when the user is not mid-utterance, so a
            notification never talks over them.
          * HUD: a toast + log line per completion, pushed via eval_js.
        """
        from core import tasks
        tasks.add_listener(self._on_task_done)
        while True:
            await asyncio.sleep(1.0)
            try:
                text = tasks.pop_speech()
                if text and self.session:
                    # Respect the user's airtime: hold the notification back
                    # if they spoke in the last 6 s, retry on the next tick.
                    quiet = time.monotonic() - getattr(self, "_last_user_speech", 0) > 6
                    if quiet:
                        await self.session.send_client_content(
                            turns={"role": "user", "parts": [{"text": (
                                "[SYSTEM NOTIFICATION] Say this to the user "
                                "briefly and naturally in their language: "
                                + text)}]},
                            turn_complete=True,
                        )
                    else:
                        from core import tasks as _t
                        _t._speak(text)   # re-queue for the next tick
            except Exception as e:
                print(f"[Tasks] speech pump error: {e}")
                await asyncio.sleep(2)

    def _on_task_done(self, task_id: str, state: str, summary_text: str) -> None:
        """Listener callback (worker thread): HUD toast + log on completion."""
        try:
            import json as _json
            from core import tasks
            icon = "✅" if state == "done" else "❌"
            title = "Task finished" if state == "done" else "Task failed"
            task = next((item for item in tasks.list_tasks() if item["id"] == task_id), None)
            timing = ""
            if task:
                timing = (
                    f" Took {tasks.format_duration(task.get('duration') or 0)} "
                    f"(estimate: {tasks.format_duration(task['estimated_seconds'])})."
                )
            self.ui.write_log(f"TASK: {title} — {summary_text[:100]}{timing}")
            payload = _json.dumps({"title": title, "text": summary_text[:200] + timing,
                                   "ok": state == "done"})
            self.ui.eval_js("window.pyTaskToast(" + payload + ");")
            self.ui.eval_js(
                "window.pySetBackgroundTasks("
                + _json.dumps(tasks.list_tasks(), ensure_ascii=False)
                + ");"
            )
        except Exception as e:
            print(f"[Tasks] HUD notify failed: {e}")

    async def _run_system_monitor(self) -> None:
        """Background task: voice alerts when metrics exceed thresholds."""
        while True:
            await asyncio.sleep(10)
            alert = await asyncio.to_thread(self._sys_monitor.check)
            if not alert:
                continue
            # Voice only; retain the alert until the assistant can actually say
            # it. Do not discard high-priority system alerts just because the
            # user or assistant was speaking when the threshold was detected.
            while not self.session:
                await asyncio.sleep(2)
            with self._speaking_lock:
                speaking = self._is_speaking
            while speaking or (time.monotonic() - self._last_user_speech) < 10:
                await asyncio.sleep(2)
                with self._speaking_lock:
                    speaking = self._is_speaking
            try:
                await self.session.send_client_content(
                    turns={"role": "user", "parts": [{"text": alert}]},
                    turn_complete=True,
                )
            except Exception as e:
                print(f"[Monitor] ⚠️ Could not send alert: {e}")

    # ── Autostart health monitor ────────────────────────────────────────────────

    async def _run_health_monitor(self) -> None:
        """Once per session: is the login launcher actually working?

        The auto-start registration lives in the OS (a Run key / LaunchAgent /
        .desktop entry) and core.autostart writes a state file every time it
        registers, runs or records a launch outcome. Nothing ever read that
        state back at runtime, so a registration that silently stopped working
        -- a Store-alias interpreter, a missing launcher, a launcher that exits
        0 without starting the app -- stayed invisible until the user rebooted
        and found JARVIS absent. This surfaces it once, in the log, off the
        event loop, and never blocks or fails a session.

        health() returns core.autostart.Result: ok/enabled/message/detail/warnings.
        A registration that has simply not run yet is ok=True, so a fresh
        install never produces a spurious warning.
        """
        try:
            from core import autostart as _autostart
            h = await asyncio.to_thread(_autostart.health)
        except Exception as e:
            # Advisory only. A health probe must never affect the session.
            print(f"[Autostart] Health check skipped: {e}")
            return
        try:
            if not getattr(h, "enabled", False):
                return                      # auto-start is off by choice
            if getattr(h, "ok", True):
                print(f"[Autostart] {h.message}")
                return
            self.ui.write_log(f"WARN: {h.message}")
            for warning in (getattr(h, "warnings", []) or []):
                self.ui.write_log(f"WARN: {warning}")
        except Exception as e:
            print(f"[Autostart] Health report skipped: {e}")

    # ── Background monitor ──────────────────────────────────────────────────────

    async def _run_background_monitor(self) -> None:
        """Check user-configured topics once per day; speak alerts when new headlines appear."""
        await asyncio.sleep(300)          # wait 5 min after startup before first check
        while True:
            if self.session:
                # Don't interrupt if user spoke recently or JARVIS is mid-sentence
                with self._speaking_lock:
                    speaking = self._is_speaking
                recent_speech = (time.monotonic() - self._last_user_speech) < 30
                if not speaking and not recent_speech:
                    try:
                        alerts = await asyncio.to_thread(monitor_check_all)
                        memory = load_memory()
                        lang_e = memory.get("identity", {}).get("language", {})
                        lang   = (lang_e.get("value", "") if isinstance(lang_e, dict) else str(lang_e)).strip() or "English"
                        for alert in alerts:
                            msg = (
                                f"{alert}\n\n"
                                f"Inform the user about this development naturally in {lang}. "
                                "One brief sentence only."
                            )
                            await self.session.send_client_content(
                                turns={"role": "user", "parts": [{"text": msg}]},
                                turn_complete=True,
                            )
                            self.ui.write_log(f"SYS: Monitor alert sent.")
                            await asyncio.sleep(6)   # gap between consecutive alerts
                    except Exception as e:
                        print(f"[Monitor] ⚠️ Background check error: {e}")
            await asyncio.sleep(1800)     # check every 30 minutes

    # ── Proactive mode ──────────────────────────────────────────────────────────

    async def _run_proactive_mode(self) -> None:
        """
        Background task: periodically checks if the user has been silent long enough,
        then hands time + memory context to Gemini so it can decide what (if anything)
        to say proactively. No hardcoded rules — Gemini makes the call.
        """
        while True:
            await asyncio.sleep(60)   # evaluate once per minute

            if not self.session:
                continue

            with self._speaking_lock:
                speaking = self._is_speaking
            if speaking:
                continue

            #2 — focus-mode gate. The ProactiveEngine is deliberately unaware of
            # focus mode; the call site decides. While the user is focusing, no
            # casual check-in fires — but the engine is NOT marked triggered, so
            # it still gets its turn the moment focus mode ends.
            try:
                if self._focus_active():
                    continue
            except Exception:
                pass
            if not self._proactive.should_trigger(self._last_user_speech):
                continue
            self._proactive.mark_triggered()

            try:
                memory       = await asyncio.to_thread(load_memory)
                monitors     = await asyncio.to_thread(list_monitors)
                recent_turns = self._session_log[-8:] if self._session_log else []
                prompt = self._proactive.build_prompt(
                    memory       = memory,
                    monitors     = monitors or None,
                    recent_turns = recent_turns or None,
                )
                await self.session.send_client_content(
                    turns={"role": "user", "parts": [{"text": prompt}]},
                    turn_complete=True,
                )
                self.ui.write_log("SYS: Proactive check-in.")
            except Exception as e:
                print(f"[Proactive] ⚠️ {e}")

    # ── Phone audio relay ────────────────────────────────────────────────────────

    async def _relay_phone_audio(self) -> None:
        """Forward phone mic PCM chunks from dashboard queue into the Gemini Live session."""
        q = self._dashboard._phone_audio_queue
        while True:
            try:
                chunk = await asyncio.wait_for(q.get(), timeout=1.0)
            except asyncio.TimeoutError:
                # No audio for 1 s → phone mic inactive, give PC mic back
                self._phone_active = False
                continue
            self._phone_active = True   # phone is streaming — silence PC mic
            with self._speaking_lock:
                speaking = self._is_speaking
            if not speaking and not self.ui.muted:
                try:
                    self.out_queue.put_nowait(chunk)
                except asyncio.QueueFull:
                    pass

    def _on_phone_connected(self) -> None:
        self.ui.write_log("SYS: Phone connected via Remote Dashboard.")
        self.ui.notify_phone_connected()

    def _on_phone_disconnected(self) -> None:
        self.ui.write_log("SYS: Phone disconnected from Remote Dashboard.")
        self.ui.notify_phone_disconnected()

    # ── dashboard command relay ─────────────────────────────────────────────

    async def _process_dashboard_commands(self) -> None:
        while True:
            try:
                text = await asyncio.wait_for(
                    self._dashboard._command_queue.get(), timeout=0.5
                )
                if not text:
                    continue
                # Wait up to 8s for session to become ready after a wake
                for _ in range(80):
                    if self.session:
                        break
                    await asyncio.sleep(0.1)
                if self.session:
                    await self.session.send_client_content(
                        turns={"role": "user", "parts": [{"text": text}]},
                        turn_complete=True,
                    )
                    self.ui.write_log(f"[Web]: {text}")
                else:
                    print(f"[Dashboard] Dropped command (no session): {text}")
            except asyncio.TimeoutError:
                pass
            except Exception as e:
                print(f"[Dashboard] Command error: {e}")
                await asyncio.sleep(0.5)

    # ── main loop ───────────────────────────────────────────────────────────

    async def run(self):
        self._loop = asyncio.get_event_loop()
        try:
            from core.selfcheck.monitor import install_asyncio
            install_asyncio(self._loop)
        except Exception:
            pass
        self._reconnect_event = asyncio.Event()

        # ── Wire the shared core services to the interface ───────────────────
        # The confirmation gate is useless without a way to ask, and a memory
        # trim is invisible without a way to say so. Both are bound once here
        # rather than passed down through every action signature.
        confirm_gate.bind(
            show = self.ui.show_confirm,
            hide = self.ui.hide_confirm,
            log  = self.ui.write_log,
            token = self.ui.set_confirm_token,
        )
        set_trim_notifier(self.ui.write_log)

        # Tell the device picker the exact rates the streams open at, from the
        # constants that actually open them — so it can never list a device that
        # cannot be opened at them. The audio pipeline gets the same constants so
        # the two cannot drift apart either.
        audio_devices.configure(SEND_SAMPLE_RATE, RECEIVE_SAMPLE_RATE)
        # Imported here, not at module scope: this is the first moment the
        # pipeline is needed, and it is the module that pulls in sounddevice.
        from core import audio_pipeline as _audio_pipeline
        _audio_pipeline.configure(CHANNELS, SEND_SAMPLE_RATE,
                                  RECEIVE_SAMPLE_RATE, CHUNK_SIZE)

        # Audio-device enumeration is warmed by the UI (ui.py) on its own worker
        # thread the moment the window is built, so the settings drawer never
        # pays for host-API enumeration on the Qt thread. Calling it again here
        # is a no-op against the warm cache.
        audio_devices.prefetch()

        # Start dashboard (optional — needs: pip install fastapi "uvicorn[standard]" cryptography)
        try:
            from dashboard.server import DashboardServer
            self._dashboard = DashboardServer()
            self._dashboard.set_connect_callback(self._on_phone_connected)
            self._dashboard.set_disconnect_callback(self._on_phone_disconnected)
            asyncio.create_task(self._dashboard.serve())
            # Runs for the whole lifetime, not just inside an active session
            asyncio.create_task(self._process_dashboard_commands())
        except Exception as e:
            print(f"[Dashboard] Disabled: {e}")
            self._dashboard = None

        while True:
            try:
                print("[JARVIS] Connecting...")
                self.ui.set_state("THINKING")
                # Guarantee genai/types are bound. The startup warm-up thread
                # usually has this done already; if it has not (or failed), the
                # import happens here. Cheap either way -- a resident module.
                _ensure_genai()
                _resumed_with = self._resume_handle is not None
                config = self._build_config()

                # Fail fast on a missing key. _get_api_key() raises rather than
                # returning '', so we stop here instead of spinning the reconnect
                # loop forever on an empty key (the old behaviour: a bare
                # ValueError every 3s, with no way to tell what was wrong).
                api_key = _get_api_key()

                # Fresh client on every reconnect — avoids stale HTTP session state.
                # The current Live model is served on v1beta; if enhanced audio
                # options are rejected, reconnect with the plain config.
                client = genai.Client(
                    api_key=api_key,
                    http_options={"api_version": LIVE_API_VERSION}
                )

                async with (
                    _live_connection(client, model=LIVE_MODEL, config=config) as session,
                    asyncio.TaskGroup() as tg,
                ):
                    self.session          = session
                    self.audio_in_queue   = asyncio.Queue()
                    self.out_queue        = asyncio.Queue(maxsize=200)
                    self._turn_done_event = asyncio.Event()
                    self._resume_update_received = False

                    # Reset transient state that must not carry over from a previous session
                    self._pending_vision       = None
                    self._vision_cam_active    = False
                    self._vision_close_pending = False
                    self._vision_busy          = False
                    self._vision_last_time     = 0.0
                    self._interrupted          = False

                    print("[JARVIS] Connected.")
                    if _resumed_with:
                        # Say it plainly: the difference between "it reconnected"
                        # and "it reconnected and still knows what we were doing"
                        # is the whole point, and it is invisible otherwise.
                        self.ui.write_log("SYS: Reconnected — conversation restored.")
                    self.ui.set_state("LISTENING")
                    self.ui.write_log("SYS: Neo online.")
                    self._replay_pending_text()   # bound to THIS session, below

                    if self._dashboard:
                        await self._dashboard.broadcast({"type": "status", "state": "active"})

                    self._reconnect_event.clear()  # ignore requests from before this session
                    tg.create_task(self._watch_reconnect())
                    tg.create_task(self._send_realtime())
                    tg.create_task(self._listen_audio())
                    tg.create_task(self._receive_audio())
                    tg.create_task(self._play_audio())
                    tg.create_task(self._run_system_monitor())
                    tg.create_task(self._run_background_monitor())
                    tg.create_task(self._run_health_monitor())
                    tg.create_task(self._run_proactive_mode())
                    tg.create_task(self._pump_task_speech())
                    if self._dashboard:
                        tg.create_task(self._relay_phone_audio())

                    # Morning briefing — fires once per process launch (if enabled)
                    if not self._briefing_sent and get_brief_enabled():
                        self._briefing_sent = True
                        tg.create_task(self._send_startup_briefing())

            except KeyboardInterrupt:
                raise
            except SystemExit:
                raise
            except BaseException as e:
                # Catches both Exception and BaseExceptionGroup (Python 3.11+
                # TaskGroup raises BaseExceptionGroup when tasks are cancelled
                # externally, which `except Exception` would miss, letting the
                # exception escape the while-loop and causing asyncio.run() to
                # start shutdown — resulting in "executor after shutdown" errors).
                # Voluntary reconnect (voice change) — not an error. Rebuild the
                # session immediately with no backoff and no scary logs.
                if _is_reconnect_signal(e):
                    if self._shutdown_requested:
                        print("[JARVIS] Shutting down after goodbye.")
                        break
                    print("[JARVIS] Voluntary reconnect requested.")
                    if not _keep_context_of(e):
                        # A deliberate clean slate (voice change) — drop the
                        # handle so the next connect really does start empty.
                        self._resume_handle = None
                    self._conn_backoff = 0
                    continue

                # Bound HERE, above its first use. The resume-handle check below
                # reads `err_str` to spot a 1011/1006 close, so binding it after
                # that block (as it was) made the code comparison raise
                # NameError on every drop that reached it — the handle-clearing
                # path could never run, and the dead handle was replayed on every
                # retry, the exact failure the block exists to prevent.
                err_str = f"{type(e).__name__}: {e}"

                # Only clear a handle when this attempt actually used it and
                # the nested server error identifies a rejected handle (or an
                # opaque transient failure happened before a replacement arrived).
                if self._resume_handle and _is_resume_handle_rejection(
                    e,
                    resumed_with_handle=_resumed_with,
                    handle_refreshed=self._resume_update_received,
                ):
                    print("[JARVIS] 🔗 Resumption handle rejected — starting a fresh session")
                    self.ui.write_log("SYS: Could not restore the conversation — starting fresh.")
                    self._resume_handle = None
                    self._conn_backoff = 0
                    continue

                err_str = str(e)
                _net_like = isinstance(e, (OSError, socket.gaierror)) or any(k in err_str for k in (
                    "getaddrinfo", "NameResolutionError", "Temporary failure in name resolution",
                ))
                if _net_like:
                    # A DNS / name-resolution failure is a network condition, not a
                    # code fault: the traceback is identical on every retry and
                    # buries the one line that matters. Print the cause only.
                    print(f"[JARVIS] Error ({type(e).__name__}): {e}")
                else:
                    print(f"[JARVIS] Error ({type(e).__name__}): {e}")
                    traceback.print_exc()

                # Enhanced audio features rejected by the server (preview API
                # drift) — drop them and reconnect with the plain config.
                if self._enhanced_live and (
                    _is_invalid_live_request(e)
                    or "INVALID_ARGUMENT" in err_str
                    or "affective" in err_str.lower()
                    or "proactiv" in err_str.lower()
                    or "Unknown name" in err_str
                    or "unexpected keyword" in err_str
                ):
                    self._enhanced_live = False
                    self._resume_handle = None
                    self.ui.write_log(
                        "SYS: Advanced audio features unavailable — reconnecting without them."
                    )
                    continue

                # No key configured at all — this is not a transient failure, so
                # retrying is pointless. Stop the loop with an actionable message.
                if isinstance(e, RuntimeError) and "No Gemini API key configured" in str(e):
                    print(f"\n[JARVIS] {e}\n")
                    self.ui.write_log(f"ERR: {e}")
                    self.ui.set_state("SLEEPING")
                    self.ui.prompt_reconfig()
                    while not self.ui._win._ready:
                        await asyncio.sleep(1)
                    print("[JARVIS] Key configured — connecting...")
                    self._conn_backoff = 3
                    continue
                # Invalid API key — stop hammering the API, prompt re-configuration
                if _is_invalid_api_key(e):
                    self.ui.write_log("ERR: API key invalid — please re-enter your key.")
                    self.ui.set_state("SLEEPING")
                    self.ui.prompt_reconfig()
                    while not self.ui._win._ready:
                        await asyncio.sleep(1)
                    print("[JARVIS] New API key saved — reconnecting...")
                    self._conn_backoff = 3  # FIX: persist the reconnect delay on the instance instead of a discarded local.
                    continue

                # A dropped Live session — the APIError's 1011/1006, however the
                # TaskGroup wrapped it. Without this branch those codes matched
                # nothing above and fell through to the else below, resetting the
                # backoff to a flat 3s so an outage produced a reconnect storm.
                is_transient = _is_transient_disconnect(e)

                # Network / timeout errors — log clearly and back off
                is_net_err = (is_transient or isinstance(e, TimeoutError)
                              or any(k in err_str for k in (
                    "TimeoutError", "timed out", "getaddrinfo", "CancelledError",
                    "ConnectionRefusedError", "OSError", "Cannot connect",
                )))
                if _is_invalid_live_request(e):
                    self._conn_backoff = 60
                    self.ui.write_log(
                        "ERR: Gemini rejected the Live request as invalid; "
                        "retrying in 60 seconds."
                    )
                elif is_net_err:
                    _conn_backoff = min(getattr(self, "_conn_backoff", 3) * 2, 60)
                    self._conn_backoff = _conn_backoff
                    # Name the most likely cause instead of a generic "couldn't
                    # connect". A getaddrinfo / name-resolution failure is almost
                    # always DNS: no internet, a VPN that isn't up, or a router /
                    # parental-control filter rewriting lookups. Saying so turns a
                    # silent retry loop into something the user can act on.
                    if isinstance(e, socket.gaierror) or "getaddrinfo" in err_str or "resolve" in err_str:
                        self.ui.write_log(
                            f"NET: Cannot reach Gemini — DNS lookup failed. "
                            f"Check your internet/VPN/filter, retrying in {_conn_backoff}s."
                        )
                    elif isinstance(e, TimeoutError):
                        self.ui.write_log(
                            f"NET: Gemini connection timed out — retrying in {_conn_backoff}s. "
                            "Use Offline Voice in the Voice panel if Ollama is running."
                        )
                    else:
                        self.ui.write_log(
                            f"NET: Connection failed — retrying in {_conn_backoff}s."
                        )
                else:
                    # A failure that is not a known transient one — a genuine
                    # logic/permission error. Retrying it in 3s forever only
                    # buries the traceback under identical repeats, so back off
                    # like any other unhandled fault rather than looping hot.
                    self._conn_backoff = min(getattr(self, "_conn_backoff", 3) * 2, 60)
            finally:
                self.session = None
                # Only save if there was a real conversation (≥3 turns)
                if len(self._session_log) >= 3:
                    asyncio.create_task(self._save_session_summary())

            self.set_speaking(False)
            self.ui.set_state("SLEEPING")

            if self._dashboard:
                await self._dashboard.broadcast({"type": "status", "state": "sleeping"})

            delay = getattr(self, "_conn_backoff", 3)
            print(f"[JARVIS] Reconnecting in {delay}s...")
            await asyncio.sleep(delay)

def main():
    from core.selfcheck.monitor import install as install_error_monitor
    install_error_monitor()
    app_logging.event("app_start", pid=_os.getpid())
    # Kick the google-genai import off on a worker thread BEFORE the window is
    # built. The ~1.25 s SDK load then overlaps JarvisUI's own construction
    # instead of delaying the first frame, and by the time the Live session
    # asks for genai.Client it is already resident.
    _warm_genai()
    ui = _nexus_ui()("face.png")       # NexusUI; the arg is accepted and ignored

    def runner():
        try:
            ui.wait_for_api_key()
            jarvis = JarvisLive(ui)
            # Mark auto-start as genuinely healthy. The login wrapper only sees
            # the launcher's exit code, which is 0 for a clean shutdown too; this
            # records the sharper fact that the app reached a running state, so
            # autostart.health() can tell a working login launch from a crash.
            try:
                from core import autostart as _autostart
                _autostart.record_startup_success()
            except Exception:
                pass
            asyncio.run(jarvis.run())
        except KeyboardInterrupt:
            app_logging.event("app_shutdown", reason="keyboard_interrupt")
        except Exception as error:
            app_logging.exception("JARVIS background runtime failed", error)
            ui.write_log(f"ERR: Neo stopped safely: {type(error).__name__}")
        finally:
            try:
                jarvis.stop_mind()
                call_manager.stop()
            except Exception:
                pass

    threading.Thread(target=runner, daemon=True).start()
    ui.root.mainloop()

if __name__ == "__main__":
    main()
