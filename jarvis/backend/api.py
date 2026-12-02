# -*- coding: utf-8 -*-
"""NEO desktop backend API, independent from any presentation layer.

The HTML page never imports Python: it asks the bridge with a small request
like ``{"method": "telemetry", "payload": {}}`` and this module answers with a
plain JSON-serialisable dict. Two rules hold everywhere:

1.  **Never raise across the boundary.** Every handler returns a dict; on error
    it returns ``{"ok": False, "error": "..."}`` so the page can show the actual
    reason instead of guessing.
2.  **Never fake data.** If a provider is not configured (no key, no process,
    no device), the answer says so — "needs_configuration" must be rendered as
    a setup card, never as a made-up number.
"""
from __future__ import annotations

import json
import os
import re
import socket
import time
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[2]          # ...\Jarvis


def _env(name: str) -> str | None:
    """Resolve a secret the app's way: .env first, then the process.

    core.secrets exposes `get()` (config key, e.g. 'gemini_api_key'), NOT
    `secret()`. The old call raised AttributeError on every lookup, the bare
    `except` swallowed it, and the fallback read only os.environ - which is
    empty under pythonw because nothing had loaded .env. So the panel reported
    "GEMINI_API_KEY is not set (.env)" on a machine where it was set.
    """
    try:
        from core.secrets import get as _secret
        value = _secret(str(name).lower())
        if value:
            return str(value).strip()
    except Exception:
        pass
    raw = os.environ.get(name, "").strip()
    return raw or None


_offline_core = None
_offline_core_lock = threading.Lock()


def _run_offline_intent(text: str):
    """Run a recognized, safety-checked Core V1 command without a model.

    Network diagnostics are deliberately excluded: a request to check the
    internet must not unexpectedly make a network request from local-only
    voice mode. If no local rule matches, the caller can ask local Ollama.
    """
    from jarvis_core.core.intents import detect
    intent = detect(text)
    if intent is None or intent.tool in {"network_check", "model_health"}:
        return None
    global _offline_core
    if _offline_core is None:
        with _offline_core_lock:
            if _offline_core is None:
                from jarvis_core.core.brain import Brain
                _offline_core = Brain(offline_only=True)
    turn = _offline_core.ask(text, allow_model=False)
    if turn.source.startswith("tool:") or turn.needs_approval:
        return turn
    return None


# ------------------------------------------------------------------ telemetry
class _Telemetry:
    """Real numbers from psutil with a small rolling window for network."""

    def __init__(self) -> None:
        self._last_net = None
        self._last_ts = 0.0
        self._net_rate = (0.0, 0.0)

    def sample(self) -> dict:
        out: dict = {"ok": True}
        try:
            import psutil
            cpu = psutil.cpu_percent(interval=None)
            per_core = psutil.cpu_percent(interval=None, percpu=True) or []
            mem = psutil.virtual_memory()
            boot = psutil.boot_time()
            up = max(0.0, time.time() - boot)

            disk = None
            try:
                du = psutil.disk_usage(str(BASE_DIR.anchor or "C:\\"))
                disk = {"used_gb": round(du.used / 2**30, 1),
                        "total_gb": round(du.total / 2**30, 1),
                        "pct": du.percent}
            except Exception:
                pass

            temp = None
            try:
                temps = psutil.sensors_temperatures() or {}
                for sheet in temps.values():
                    for row in sheet:
                        if row.current:
                            temp = float(row.current)
                            break
                    if temp:
                        break
            except Exception:
                temp = None

            bat = None
            try:
                b = psutil.sensors_battery()
                if b:
                    secs = b.secsleft if isinstance(b.secsleft, (int, float)) else None
                    bat = {"pct": round(b.percent, 0),
                           "plugged": bool(b.power_plugged),
                           "mins_left": (secs / 60.0) if secs and secs > 0 else None}
            except Exception:
                bat = None

            try:
                counters = psutil.net_io_counters()
                now = time.time()
                if self._last_net is not None and now > self._last_ts:
                    dt = now - self._last_ts
                    self._net_rate = (
                        max(0.0, (counters.bytes_recv - self._last_net[0]) / dt / 1e6),
                        max(0.0, (counters.bytes_sent - self._last_net[1]) / dt / 1e6),
                    )
                self._last_net = (counters.bytes_recv, counters.bytes_sent)
                self._last_ts = now
            except Exception:
                pass

            top = []
            for proc in psutil.process_iter(["pid", "name", "memory_info", "cpu_percent"]):
                try:
                    info = proc.info
                    mem_bytes = info["memory_info"].rss if info["memory_info"] else 0
                    top.append((info["name"], info["pid"], mem_bytes, info["cpu_percent"] or 0.0))
                except Exception:
                    continue
            top.sort(key=lambda t: t[2], reverse=True)

            out["telemetry"] = {
                "cpu": round(cpu, 1),
                "cores": [round(c, 1) for c in per_core[:16]],
                "core_count": os.cpu_count() or 0,
                "cpu_freq": _cpu_freq(),
                "ram_pct": round(mem.percent, 1),
                "ram_used": round(mem.used / 2**30, 2),
                "ram_total": round(mem.total / 2**30, 2),
                "swap_pct": round(psutil.swap_memory().percent, 1),
                "temp_c": temp,
                "battery": bat,
                "net_down": round(self._net_rate[0], 2),
                "net_up": round(self._net_rate[1], 2),
                "disk": disk,
                "uptime_s": int(up),
                "boot_iso": time.strftime("%H:%M", time.localtime(boot)),
                "top": [
                    {"name": n, "pid": pid,
                     "mem_mb": round(mem_bytes / 2**20, 1),
                     "cpu": round(cp, 1)}
                    for n, pid, mem_bytes, cp in top[:6]
                ],
            }
        except Exception as exc:
            return {"ok": False, "error": f"telemetry failed: {exc}"}
        return out


def _cpu_freq() -> float | None:
    try:
        import psutil
        f = psutil.cpu_freq()
        return round(f.current, 2) if f else None
    except Exception:
        return None


# -------------------------------------------------------------------- agents
_AGENT_DEFS = [
    {"id": "vscode",  "name": "VS Code",     "needles": ("code",)},
    {"id": "cursor",  "name": "Cursor",      "needles": ("cursor",)},
    {"id": "claude",  "name": "Claude Code", "needles": ("claude",)},
    {"id": "codex",   "name": "Codex",       "needles": ("codex",)},
    {"id": "gemini",  "name": "Gemini CLI",  "needles": ("gemini",)},
    {"id": "neo",     "name": "NEO",         "needles": ()},
]


def _scan_agents() -> dict:
    found = {_a["id"]: None for _a in _AGENT_DEFS}
    try:
        import psutil
        me = os.getpid()
        for proc in psutil.process_iter(["pid", "name", "cmdline", "create_time"]):
            try:
                info = proc.info
                if info["pid"] == me:
                    continue
                exe = (info["name"] or "").lower()
                cmdline = " ".join(info["cmdline"] or []).lower()[:300]
                for a in _AGENT_DEFS[:-1]:
                    if found[a["id"]]:
                        continue
                    if exe.startswith(a["needles"]) or any(
                        n in cmdline or n == exe for n in a["needles"] if n
                    ):
                        started = time.strftime(
                            "%H:%M", time.localtime(info["create_time"] or 0)
                        )
                        found[a["id"]] = {"pid": info["pid"], "started": started}
            except Exception:
                continue
    except Exception as exc:
        return {"ok": False, "error": f"agent scan failed: {exc}"}

    agents = []
    for a in _AGENT_DEFS:
        if a["id"] == "neo":
            agents.append({"id": a["id"], "name": a["name"], "state": "active",
                           "detail": "Core runtime · this process"})
        elif found[a["id"]]:
            agents.append({"id": a["id"], "name": a["name"], "state": "active",
                           "detail": f"Process running since {found[a['id']]['started']} · pid {found[a['id']]['pid']}"})
        else:
            agents.append({"id": a["id"], "name": a["name"], "state": "idle",
                           "detail": "Not detected on this machine"})
    return {"ok": True, "agents": agents}


# ---------------------------------------------------------------------- chat
class _ConnectivityMonitor:
    """Low-frequency connectivity probe; never sends provider credentials."""

    def __init__(self, changed, interval: float = 25.0) -> None:
        self._changed = changed
        self._interval = interval
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._online: bool | None = None
        self._thread = threading.Thread(target=self._run, name="jarvis-connectivity",
                                        daemon=True)
        self._thread.start()

    @staticmethod
    def probe(timeout: float = 1.5) -> bool:
        """Return online when any supported cloud API host is reachable.

        Do not tie connectivity to Gemini alone: DNS/filtering/provider outages
        can affect one vendor while NVIDIA, OpenAI, Anthropic or OpenRouter is
        available. This probe sends no credentials or request content.
        """
        hosts = ("generativelanguage.googleapis.com", "integrate.api.nvidia.com",
                 "api.openai.com", "api.anthropic.com", "openrouter.ai")
        deadline = time.monotonic() + max(0.1, float(timeout))
        for host in hosts:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                with socket.create_connection((host, 443), timeout=remaining):
                    return True
            except OSError:
                continue
        return False

    def online(self) -> bool:
        with self._lock:
            cached = self._online
        if cached is not None:
            return cached
        value = self.probe()
        with self._lock:
            changed = self._online is None
            self._online = value
        if changed:
            threading.Thread(target=self._changed, args=(value,),
                             name="jarvis-provider-health", daemon=True).start()
        return value

    def _run(self) -> None:
        while not self._stop.is_set():
            value = self.probe()
            with self._lock:
                changed = value != self._online
                self._online = value
            if changed:
                self._changed(value)
            self._stop.wait(self._interval)

    def close(self) -> None:
        self._stop.set()


def _configure_request_timeout(provider, online: bool) -> None:
    """Apply bounded provider deadlines while respecting Gemini's API floor."""
    timeout = float(getattr(provider, "timeout", 60.0) or 60.0)
    if online and getattr(provider, "id", "") == "gemini":
        provider.timeout = max(15.0, min(timeout, 30.0))
    else:
        provider.timeout = min(timeout, 5.0 if online else 3.0)


class _Chat:
    """Stream text through the shared router with explicit Gemini/Ollama policy."""

    PROMPT = (
        "You are Neo, the user's personal desktop AI created by Jspark-Makes. "
        "Be concise, precise and warm. Use plain text; no markdown headings."
    )
    GEMINI_RETRY_SECONDS = 90.0

    def __init__(self, push=None) -> None:
        self.history: list[dict] = []
        self._push = push
        self._send_lock = threading.Lock()
        self._stop_lock = threading.Lock()
        self._status_lock = threading.Lock()
        self._stop_event: threading.Event | None = None
        self._gemini_blocked_until = 0.0
        self._last_provider = ""
        self._provider_status = "CHECKING CONNECTION"
        self._pending_provider_status: tuple[str, str, str] | None = None
        self._response_generation = 0
        self._router_cache_key = None
        self._router_cache = None
        self._router_cache_at = 0.0
        self._monitor = _ConnectivityMonitor(self._on_connectivity_change)
        self._tool_declarations = None
        self._tool_executor = None

    def configure_tools(self, declarations, executor) -> None:
        """Bind the same permission-checked tools used by voice chat."""
        self._tool_declarations = declarations
        self._tool_executor = executor

    def _emit(self, event: str, data: dict) -> None:
        if self._push:
            try:
                self._push(event, data)
            except Exception:
                pass

    @property
    def provider_status(self) -> str:
        with self._status_lock:
            return self._provider_status

    @property
    def busy(self) -> bool:
        return self._send_lock.locked()

    def _settings_and_preferences(self):
        from intelligence.config import load_settings

        settings = load_settings()
        try:
            from memory import config_manager
            prefs = config_manager.load_api_keys().get("ai_routing_preferences")
        except Exception:
            prefs = None
        prefs = prefs if isinstance(prefs, dict) else {}
        return settings, prefs

    @staticmethod
    def _apply_model_preference(provider, model: str) -> None:
        model = str(model or "").strip()
        if model:
            provider.models = ()
            provider.default_model_hint = model

    def _provider_healthy(self, provider_id: str, model: str = "") -> bool:
        settings, _prefs = self._settings_and_preferences()
        provider = settings.by_id().get(provider_id)
        if provider is None or not provider.configured:
            return False
        self._apply_model_preference(provider, model)
        provider.timeout = 8.0
        return provider.health(refresh=True).ok

    def _on_connectivity_change(self, online: bool) -> None:
        with self._status_lock:
            response_generation = self._response_generation
        try:
            _settings, prefs = self._settings_and_preferences()
            mode = str(prefs.get("mode") or "automatic")
            gemini_model = str(prefs.get("gemini_model") or "")
            nvidia_model = str(prefs.get("nvidia_model") or "")
            openai_model = str(prefs.get("openai_model") or "")
            anthropic_model = str(prefs.get("anthropic_model") or "")
            ollama_model = str(prefs.get("ollama_model") or "")
            gemini_ok = (online and mode not in ("ollama", "nvidia")
                         and self._provider_healthy("gemini", gemini_model))
            if gemini_ok:
                self._gemini_blocked_until = 0.0
                status = "ONLINE — GEMINI"
                provider = "gemini"
            elif mode == "nvidia":
                if online and self._provider_healthy("nvidia", nvidia_model):
                    status, provider = "NVIDIA NIM — MANUAL MODE", "nvidia"
                else:
                    status, provider = "NO AI PROVIDER AVAILABLE", ""
            elif mode == "gemini":
                status, provider = "NO AI PROVIDER AVAILABLE", ""
            elif mode == "ollama":
                if self._provider_healthy("ollama", ollama_model):
                    status, provider = "OLLAMA — MANUAL MODE", "ollama"
                else:
                    status, provider = "NO AI PROVIDER AVAILABLE", ""
            elif not online:
                ollama_ok = self._provider_healthy("ollama", ollama_model)
                if ollama_ok:
                    status, provider = "OFFLINE — OLLAMA", "ollama"
                else:
                    status, provider = "NO AI PROVIDER AVAILABLE", ""
            else:
                if mode == "automatic":
                    self._gemini_blocked_until = (
                        time.monotonic() + self.GEMINI_RETRY_SECONDS)
                nvidia_ok = self._provider_healthy("nvidia", nvidia_model)
                openai_ok = self._provider_healthy("openai", openai_model)
                anthropic_ok = self._provider_healthy("anthropic", anthropic_model)
                ollama_ok = self._provider_healthy("ollama", ollama_model)
                if nvidia_ok:
                    status, provider = "NVIDIA NIM — FALLBACK READY", "nvidia"
                elif openai_ok:
                    status, provider = "OPENAI — FALLBACK READY", "openai"
                elif anthropic_ok:
                    status, provider = "ANTHROPIC — FALLBACK READY", "anthropic"
                elif ollama_ok and mode == "automatic":
                    status, provider = "CLOUD AI UNAVAILABLE — USING OLLAMA", "ollama"
                elif ollama_ok:
                    status, provider = "OFFLINE — OLLAMA", "ollama"
                else:
                    status, provider = "NO AI PROVIDER AVAILABLE", ""
            if self.busy:
                with self._status_lock:
                    if response_generation == self._response_generation:
                        self._pending_provider_status = (status, provider, "")
            else:
                self._set_provider_status(
                    status, provider, "", announce=True,
                    expected_response_generation=response_generation)
        except Exception as exc:
            self._set_provider_status(
                "NO AI PROVIDER AVAILABLE", "", "", False,
                expected_response_generation=response_generation)
            self._emit("log", {"text": f"Provider status check failed: {exc}"})

    def _set_provider_status(self, status: str, provider: str,
                             model: str, announce: bool,
                             expected_response_generation: int | None = None) -> None:
        with self._status_lock:
            if (expected_response_generation is not None
                    and expected_response_generation != self._response_generation):
                return
            previous = self._last_provider
            self._provider_status = status
            if provider:
                self._last_provider = provider
        switched = bool(announce and previous and provider and previous != provider)
        self._emit("provider.status", {
            "status": status, "provider": provider, "model": model,
            "online": self._monitor.online(), "switched": switched,
        })

    def _flush_pending_provider_status(self) -> None:
        with self._status_lock:
            pending = self._pending_provider_status
            self._pending_provider_status = None
        if pending:
            self._set_provider_status(*pending, announce=True)

    def _router(self, online: bool, mode: str, prefs: dict):
        from intelligence.router import ModelRouter

        model_prefs = tuple(sorted((str(key), str(value))
                                   for key, value in prefs.items()
                                   if key.endswith("_model")))
        cache_key = (bool(online), str(mode), model_prefs)
        if (self._router_cache is not None and self._router_cache_key == cache_key
                and time.monotonic() - self._router_cache_at < 30.0):
            return self._router_cache
        settings, _ = self._settings_and_preferences()
        providers = settings.by_id()
        gemini = providers.get("gemini")
        nvidia = providers.get("nvidia")
        openai = providers.get("openai")
        anthropic = providers.get("anthropic")
        ollama = providers.get("ollama")
        self._apply_model_preference(
            gemini, str(prefs.get("gemini_model") or "")) if gemini else None
        self._apply_model_preference(
            nvidia, str(prefs.get("nvidia_model") or "")) if nvidia else None
        self._apply_model_preference(
            openai, str(prefs.get("openai_model") or "")) if openai else None
        self._apply_model_preference(
            anthropic, str(prefs.get("anthropic_model") or "")) if anthropic else None
        self._apply_model_preference(
            ollama, str(prefs.get("ollama_model") or "")) if ollama else None
        # Keep cloud failures from turning one chat turn into a long wait.
        # The router still gets time for ordinary responses but can fall back
        # to the next provider or local Ollama quickly when a vendor stalls.
        # Gemini rejects deadlines below its API minimum (the 5s client
        # timeout was returned as INVALID_ARGUMENT, before generation began).
        # Keep its valid deadline at 15s; other cloud providers retain the
        # short timeout so a failed candidate can fall through quickly.
        for provider in (gemini, nvidia, openai, anthropic):
            if provider:
                _configure_request_timeout(provider, online)
        if ollama:
            # Use the user's selected model directly. A health probe here added
            # a synchronous localhost round trip to every message; the actual
            # chat request confirms availability and returns a real error.
            ollama.timeout = 120.0
            selected = str(prefs.get("ollama_model") or ollama.default_model_hint or "")
            if selected:
                ollama.models = ()
                ollama.default_model_hint = selected
        if mode == "ollama":
            chosen = [ollama] if ollama else []
            settings.priority = ("ollama",)
        elif mode == "gemini":
            chosen = [gemini] if gemini else []
            settings.priority = ("gemini",)
        elif mode == "nvidia":
            chosen = [nvidia] if nvidia else []
            settings.priority = ("nvidia",)
        elif online:
            chosen = [p for p in (gemini, nvidia, openai, anthropic, ollama) if p is not None]
            settings.priority = ("gemini", "nvidia", "openai", "anthropic", "ollama")
        else:
            chosen = [ollama] if ollama else []
            settings.priority = ("ollama",)
        settings.providers = tuple(chosen)
        self._router_cache_key = cache_key
        self._router_cache = ModelRouter(settings=settings)
        self._router_cache_at = time.monotonic()
        return self._router_cache

    def _task_router(self, local_only: bool = False):
        """Use the chat provider order for non-streaming feature requests too."""
        from intelligence.types import RoutingError

        _settings, prefs = self._settings_and_preferences()
        mode = str(prefs.get("mode") or "automatic")
        if mode not in ("automatic", "ollama", "gemini", "nvidia"):
            mode = "automatic"
        if local_only:
            mode = "ollama"
        online = False if local_only else self._monitor.online()
        if mode in ("gemini", "nvidia") and not online:
            raise RoutingError(f"{mode.title()} mode requires an internet connection.")
        route_online = online
        if mode == "automatic" and online and time.monotonic() < self._gemini_blocked_until:
            route_online = False
        return self._router(route_online, mode, prefs)

    def invalidate_router(self) -> None:
        self._router_cache_key = None
        self._router_cache = None
        self._router_cache_at = 0.0

    def stop(self) -> dict:
        with self._stop_lock:
            event = self._stop_event
        if event is not None:
            event.set()
        return {"ok": True, "stopped": bool(event)}

    def send(self, payload: dict) -> dict:
        result = self._send_serialized(payload)
        if result.get("provider"):
            with self._status_lock:
                self._pending_provider_status = None
        else:
            self._flush_pending_provider_status()
        return result

    def _send_serialized(self, payload: dict) -> dict:
        text = str(payload.get("text") or "").strip()
        if not text:
            return {"ok": False, "error": "empty message"}
        # Deterministic local controls must stay available when cloud AI is
        # offline, Gemini is selected, or provider setup is incomplete.
        with self._send_lock:
            self.history = self.history[-38:]
            try:
                from core.features.vynex import route_command
                music_reply = route_command(text)
            except Exception:
                music_reply = None
            if music_reply:
                self.history.extend(({"role": "user", "text": text},
                                     {"role": "assistant", "text": music_reply}))
                self._emit("chat.delta", {"text": music_reply, "replace": True})
                self._emit("jarvis.state", {"state": "SPEAKING"})
                return {"ok": True, "reply": music_reply, "provider": "local-command"}
            try:
                from core.features.computer_use import desktop
                if desktop.is_computer_use_request(text):
                    local_only = bool(payload.get("local_only"))
                    router = self._task_router(local_only=local_only)
                    computer_reply = desktop.route_command(
                        text, router=router, local_only=local_only,
                        on_update=lambda event: self._emit("computer.progress", event))
                else:
                    computer_reply = None
            except Exception as exc:
                computer_reply = f"Computer Use stopped safely: {exc}"
            if computer_reply:
                self.history.extend(({"role": "user", "text": text},
                                     {"role": "assistant", "text": computer_reply}))
                self._emit("chat.delta", {"text": computer_reply, "replace": True})
                self._emit("jarvis.state", {"state": "SPEAKING"})
                return {"ok": True, "reply": computer_reply, "provider": "computer-use"}
        with self._send_lock:
            local_only = bool(payload.get("local_only"))
            try:
                turn = _run_offline_intent(text)
            except Exception as exc:
                # A broken optional Core V1 tool must not take down chat.
                print(f"[OfflineCore] {type(exc).__name__}: {exc}")
                turn = None
            if turn is not None:
                reply = str(turn.reply or "").strip()
                if reply:
                    self.history.extend(({"role": "user", "text": text},
                                         {"role": "assistant", "text": reply}))
                    self._emit("chat.delta", {"text": reply, "replace": True})
                    self._emit("chat.provider", {
                        "provider": "local-offline-tool" if local_only else "local-command",
                        "model": str((turn.intent or {}).get("tool") or "JARVIS Core"),
                    })
                    self._emit("jarvis.state", {"state": "SPEAKING"})
                    return {"ok": True, "reply": reply,
                            "provider": "local-offline-tool" if local_only else "local-command",
                            "approval_required": bool(turn.needs_approval)}
            network_online = False if local_only else self._monitor.online()
            route_online = network_online
            try:
                _settings, prefs = self._settings_and_preferences()
                mode = str(prefs.get("mode") or "automatic")
                if mode not in ("automatic", "ollama", "gemini", "nvidia"):
                    mode = "automatic"
                if local_only:
                    mode = "ollama"
                if mode in ("gemini", "nvidia") and not network_online:
                    provider_name = "NVIDIA NIM" if mode == "nvidia" else "Gemini"
                    return {"ok": False, "error": f"{provider_name} mode requires an internet connection."}
                if (mode == "automatic" and network_online
                        and time.monotonic() < self._gemini_blocked_until):
                    route_online = False
                router = self._router(route_online, mode, prefs)
            except Exception as exc:
                return {"ok": False, "error": f"AI routing setup failed: {exc}"}

            self.history = self.history[-38:]
            self.history.append({"role": "user", "text": text})
            stop_event = threading.Event()
            with self._stop_lock:
                self._stop_event = stop_event
            self._emit("jarvis.state", {"state": "THINKING"})
            reply_parts: list[str] = []
            current_provider = ""
            response_started = time.perf_counter()
            first_token_at: float | None = None
            last_delta_at = 0.0
            last_delta_text = ""

            def on_provider(provider: str, model: str) -> None:
                nonlocal current_provider, last_delta_at, last_delta_text
                if current_provider and provider != current_provider:
                    reply_parts.clear()
                    last_delta_text = ""
                    last_delta_at = 0.0
                    self._emit("chat.delta", {"text": "", "replace": True})
                current_provider = provider
                self._emit("chat.provider", {"provider": provider, "model": model})

            def on_token(token: str) -> None:
                nonlocal first_token_at, last_delta_at, last_delta_text
                if first_token_at is None:
                    first_token_at = time.perf_counter()
                    self._emit("performance.response", {
                        "provider": current_provider,
                        "first_visible_ms": round((first_token_at-response_started)*1000),
                        "total_ms": None,
                    })
                reply_parts.append(token)
                now = time.perf_counter()
                # Show the first token immediately, then cap UI refreshes at
                # 25 Hz instead of rebuilding the full chat bubble per token.
                if not last_delta_text or now - last_delta_at >= 0.04:
                    last_delta_text = "".join(reply_parts)
                    last_delta_at = now
                    self._emit("chat.delta", {"text": last_delta_text})

            from intelligence.types import ChatRequest, Message, RoutingError
            from core.personality import apply as apply_personality
            complexity = ("high" if re.search(
                r"\b(code|coding|research|analy[sz]e|compare|debug|architecture|"
                r"long document|step.by.step|in depth)\b", text, re.I)
                else "medium")
            # Online automatic mode uses cloud first for quick answers and
            # falls back through providers to Ollama. Local-only is reserved
            # for explicit offline/private requests.
            privacy = "local_only" if local_only else "any"
            action_request = bool(
                self._tool_executor and self._tool_declarations
                and re.search(
                    r"\b(open|launch|start|close|quit|install|uninstall|run|execute|"
                    r"search|find|download|save|create|make|build|edit|modify|delete|"
                    r"remove|move|copy|rename|send|play|pause|resume|skip|turn|switch|"
                    r"enable|disable|set|change|take|capture|screenshot|check|scan|"
                    r"repair|fix|control|use|book|track|show|display|clean|restart|"
                    r"generate|briefing|"
                    r"shutdown|lock|unlock|gesture|feature|task)\b", text, re.I))
            declarations = ()
            if action_request:
                try:
                    declarations = tuple(self._tool_declarations())
                except Exception as exc:
                    print(f"[Chat tools] Could not load tool list: {exc}")
                    action_request = False
            request_system = apply_personality(self.PROMPT)
            if declarations:
                request_system += (
                    " For requests to perform actions, use the supplied tools. "
                    "Never claim an action succeeded until the tool result confirms it."
                )
            request = ChatRequest(
                messages=tuple(Message(
                    "assistant" if item["role"] == "assistant" else "user",
                    str(item["text"])) for item in self.history),
                system=request_system,
                temperature=0.2, max_tokens=512,
                privacy=privacy,
                complexity=complexity,
                tools=declarations,
            )
            try:
                result = router.stream(request, on_token, stop_event, on_provider)
            except RoutingError as exc:
                self.history.pop()
                if any(label.startswith("gemini/") for label, _ in exc.attempts):
                    self._gemini_blocked_until = time.monotonic() + self.GEMINI_RETRY_SECONDS
                self._emit("jarvis.state", {"state": "ERROR"})
                status = "NO AI PROVIDER AVAILABLE"
                self._set_provider_status(status, "", "", False)
                return {"ok": False, "error": str(exc)}
            except Exception as exc:
                self.history.pop()
                self._emit("jarvis.state", {"state": "ERROR"})
                return {"ok": False, "error": f"AI request failed: {exc}"}
            finally:
                with self._stop_lock:
                    if self._stop_event is stop_event:
                        self._stop_event = None

            if result.tool_calls:
                allowed = {str(tool.get("name")) for tool in declarations
                           if isinstance(tool, dict) and tool.get("name")}
                outcomes = []
                for call in result.tool_calls[:3]:
                    name = str(call.get("name") or "")
                    args = call.get("args")
                    if name not in allowed or not isinstance(args, dict):
                        outcomes.append("I blocked an invalid or unavailable tool request.")
                        continue
                    try:
                        outcome = str(self._tool_executor(name, args) or "Done.")
                    except Exception as exc:
                        outcome = f"{name} failed safely: {exc}"
                    outcomes.append(outcome)
                reply = "\n".join(outcomes).strip()
                reply_parts.clear()
                last_delta_text = ""
                self._emit("chat.delta", {"text": reply, "replace": True})
            else:
                reply = "".join(reply_parts).strip() or result.text.strip()
            if not reply:
                self.history.pop()
                if stop_event.is_set():
                    return {"ok": True, "reply": "", "stopped": True}
                self._emit("jarvis.state", {"state": "ERROR"})
                return {"ok": False, "error": "The selected provider returned an empty answer."}
            if reply != last_delta_text:
                self._emit("chat.delta", {"text": reply})
            self.history.append({"role": "assistant", "text": reply})
            if current_provider == "gemini":
                self._gemini_blocked_until = 0.0
                status = "ONLINE — GEMINI"
            elif current_provider == "nvidia":
                if mode == "nvidia":
                    status = "NVIDIA NIM — MANUAL MODE"
                else:
                    if mode == "automatic" and network_online:
                        self._gemini_blocked_until = (
                            time.monotonic() + self.GEMINI_RETRY_SECONDS)
                    status = "USING NVIDIA NIM FALLBACK"
            elif current_provider == "openai":
                if mode == "automatic" and network_online:
                    self._gemini_blocked_until = (
                        time.monotonic() + self.GEMINI_RETRY_SECONDS)
                status = "USING OPENAI FALLBACK"
            elif current_provider == "anthropic":
                if mode == "automatic" and network_online:
                    self._gemini_blocked_until = (
                        time.monotonic() + self.GEMINI_RETRY_SECONDS)
                status = "USING ANTHROPIC FALLBACK"
            elif mode == "automatic" and network_online:
                status = "USING OLLAMA FALLBACK"
            elif mode == "nvidia":
                status = "NVIDIA NIM — MANUAL MODE"
            elif mode == "ollama":
                status = "OLLAMA — MANUAL MODE"
            else:
                status = "OFFLINE — OLLAMA"
            with self._status_lock:
                self._response_generation += 1
                self._pending_provider_status = None
            self._set_provider_status(status, result.provider, result.model, True)
            self._emit("performance.response", {
                "provider": result.provider, "model": result.model,
                "first_visible_ms": (round((first_token_at-response_started)*1000)
                                     if first_token_at is not None else None),
                "provider_ms": round(float(result.latency_s or 0)*1000),
                "total_ms": round((time.perf_counter()-response_started)*1000),
            })
            self._emit("jarvis.state", {"state": "SPEAKING"})
            return {
                "ok": True, "reply": reply, "history": self.history[-40:],
                "provider": result.provider, "model": result.model,
                "stopped": stop_event.is_set(),
                "latency_s": result.latency_s,
            }

    def clear(self) -> dict:
        with self._send_lock:
            self.history = []
        return {"ok": True}

    def history_snapshot(self) -> dict:
        with self._send_lock:
            return {"ok": True, "history": list(self.history[-40:])}

    def close(self) -> None:
        self.stop()
        self._monitor.close()


# ------------------------------------------------------------------- flights
class _Flights:
    """Wraps jarvis.flights.live.FlightFeed and streams compact snapshots."""

    def __init__(self, push) -> None:
        self._push = push
        self._feed = None
        self._lock_free = True
        self.last_error: str | None = None
        self.last_count = 0
        self.last_ts = 0.0

    @property
    def running(self) -> bool:
        # FlightFeed.running is a @property returning a bool, so it is READ, not
        # called. `self._feed.running()` raised "TypeError: 'bool' object is not
        # callable" - the previous desktop shell consulted this, and the
        # window could not be closed: the exception fired on every attempt.
        try:
            return bool(self._feed and self._feed.running)
        except Exception:
            return False

    def _on_record(self, payload) -> None:
        try:
            # FlightFeed hands over a ready payload ({"aircraft": [...],
            # "count": n, ...}), not a bare list of records. Treating it as a
            # list made len() return the dict's key count and the slice a list
            # of dicts, so the panel would have shown junk forever.
            data = payload if isinstance(payload, dict) else {}
            planes = [p for p in (data.get("aircraft") or []) if isinstance(p, dict)]
            self.last_count = int(data.get("count") or len(planes))
            self.last_ts = time.time()
            # push(event_type, data) - TWO arguments. This used to pass a single
            # {"type": ..., "data": ...} dict, so every aircraft update raised
            # "push() missing 1 required positional argument: 'data'" and the
            # globe never received a single position. The exception was caught
            # right here into last_error, so the panel just said "feed offline"
            # while the OpenSky poller was running perfectly.
            self._push("flights", {
                "running": True, "count": self.last_count, "ts": self.last_ts,
                "total_seen": data.get("total_seen"),
                "updated_at": data.get("updated_at"),
                "caption": data.get("caption"),
                "aircraft": planes[:900],
            })
        except Exception as exc:
            self.last_error = f"push failed: {exc}"

    def toggle(self, payload: dict) -> dict:
        want = bool(payload.get("enabled"))
        if want == self.running:
            return self.status()
        err = None
        if want:
            try:
                from jarvis.flights.live import FlightFeed
                # on_update, not on_records: the latter is not a parameter, so
                # this raised TypeError every time the feed was switched on and
                # the panel reported it as a credentials problem.
                self._feed = FlightFeed(on_update=self._on_record)
                self._feed.start()
            except Exception as exc:
                err = str(exc)
                self._feed = None
        else:
            try:
                if self._feed:
                    self._feed.stop()
            finally:
                self._feed = None
        if err:
            # Only call it a credential problem when it actually is one. The old
            # message blamed .env for every failure, including a TypeError from
            # this very call, which sent the user looking in the wrong place.
            low = err.lower()
            auth = any(w in low for w in ("credential", "client_id", "token",
                                          "401", "403", "unauthor"))
            return {"ok": False,
                    "error": f"OpenSky feed failed: {err}",
                    "hint": ("Set OPENSKY_CLIENT_ID / OPENSKY_CLIENT_SECRET in .env"
                             if auth else "See logs/jarvis.jsonl for details")}
        return self.status()

    def status(self) -> dict:
        s = {
            "ok": True,
            "running": self.running,
            "count": self.last_count,
            "ts": self.last_ts,
            "error": self.last_error,
        }
        if self._feed:
            try:
                s["caption"] = self._feed.caption()
            except Exception:
                pass
        return s


def _plane_dict(r) -> dict:
    try:
        from jarvis.flights.live import vertical_phase, likely_operator
        phase = vertical_phase(getattr(r, "vertical_rate_ms", None))
        op = likely_operator(getattr(r, "callsign", ""))
        alt = getattr(r, "altitude_m", None)
        vel = getattr(r, "velocity_ms", None)
        hdg = getattr(r, "heading", None)
        return {
            "icao24": r.icao24, "callsign": (r.callsign or "").strip(),
            "lat": round(r.latitude, 4), "lon": round(r.longitude, 4),
            "alt_ft": round(alt * 3.28084) if alt is not None else None,
            "kts": round(vel * 1.94384) if vel is not None else None,
            "hdg": round(hdg) if hdg is not None else None,
            "phase": phase, "operator": op,
        }
    except Exception:
        return {"icao24": getattr(r, "icao24", "?"), "lat": r.latitude, "lon": r.longitude}


# ---------------------------------------------------------------- files
_DRIVER = "C:\\"


def _files_list(payload: dict) -> dict:
    path = Path(payload.get("path") or _DRIVER)
    if not path.exists():
        return {"ok": False, "error": f"Path not found: {path}"}
    try:
        entries = []
        for child in path.iterdir():
            try:
                stat = child.stat()
                entries.append({
                    "name": child.name, "path": str(child),
                    "dir": child.is_dir(),
                    "size": stat.st_size if child.is_file() else None,
                    "mtime": int(stat.st_mtime),
                })
            except Exception:
                entries.append({"name": child.name, "path": str(child),
                                "dir": child.is_dir(), "size": None, "mtime": 0})
        order = bool(payload.get("dirs_first", True))
        entries.sort(key=lambda e: (order and not e["dir"], str(e["name"]).lower()))
        limit = int(payload.get("limit") or 400)
        return {"ok": True, "path": str(path), "parent": str(path.parent),
                "entries": entries[:limit]}
    except Exception as exc:
        return {"ok": False, "error": f"Cannot list {path}: {exc}"}


def _files_search(payload: dict) -> dict:
    root = Path(payload.get("root") or BASE_DIR)
    q = str(payload.get("query") or "").lower()
    if not q:
        return {"ok": False, "error": "empty query"}
    hits, skipped = [], 0
    try:
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in
                           {".git", "__pycache__", "node_modules",
                            "web_ui\\cesium", "cesium", ".venv", "venv"}][:40]
            for name in filenames:
                if q in name.lower():
                    p = Path(dirpath) / name
                    try:
                        st = p.stat()
                        hits.append({"name": name, "path": str(p), "dir": False,
                                     "size": st.st_size, "mtime": int(st.st_mtime)})
                    except Exception:
                        hits.append({"name": name, "path": str(p), "dir": False,
                                     "size": None, "mtime": 0})
                    if len(hits) >= 150:
                        raise StopIteration
            if len(hits) >= 150:
                break
    except StopIteration:
        skipped = 1
    except Exception as exc:
        return {"ok": False, "error": f"search failed: {exc}"}
    return {"ok": True, "hits": hits, "truncated": bool(skipped)}


def _os_open(payload: dict) -> dict:
    path = str(payload.get("path") or "")
    if not path or ".." in path:
        return {"ok": False, "error": "invalid path"}
    if not Path(path).exists():
        return {"ok": False, "error": f"not found: {path}"}
    try:
        os.startfile(path)                                   # noqa: S606
        return {"ok": True, "opened": path}
    except Exception as exc:
        return {"ok": False, "error": f"Cannot open: {exc}"}


def _os_reveal(payload: dict) -> dict:
    path = Path(str(payload.get("path") or ""))
    if not path.exists():
        return {"ok": False, "error": f"not found: {path}"}
    try:
        import subprocess
        subprocess.Popen(["explorer", "/select,", str(path)])
        return {"ok": True}
    except Exception as exc:
        return {"ok": False, "error": f"Cannot reveal: {exc}"}


# ---------------------------------------------------------- productivity/automation
def _todos(payload: dict) -> dict:
    try:
        from memory import memory_manager as mm
        entries = [e for e in mm.all_entries_for_ui()
                   if e.get("category") == "todo" and e.get("active")]
        return {"ok": True, "todos": entries}
    except Exception as exc:
        return {"ok": False, "error": f"Cannot read todos: {exc}"}


def _todos_add(payload: dict) -> dict:
    try:
        from memory import memory_manager as mm
        key = str(payload.get("key") or "").strip()
        if not key:
            return {"ok": False, "error": "empty todo"}
        value = str(payload.get("value") or "open").strip() or "open"
        mm.remember(key, value, category="todo")
        return {"ok": True}
    except Exception as exc:
        return {"ok": False, "error": f"Cannot save todo: {exc}"}


def _todos_del(payload: dict) -> dict:
    try:
        from memory import memory_manager as mm
        key = str(payload.get("key") or "")
        mm.forget(key, category="todo")
        return {"ok": True}
    except Exception as exc:
        return {"ok": False, "error": f"Cannot delete todo: {exc}"}


def _bg_tasks(_: dict) -> dict:
    try:
        from core import tasks as T
        rows = T.list_tasks() or []
        out = []
        for r in rows:
            if isinstance(r, dict):
                keep = ("id", "task_id", "name", "desc", "status", "state", "pct",
                        "progress", "eta", "started", "kind")
                out.append({k: r.get(k) for k in keep if k in r})
            else:
                out.append({"name": str(r)})
        return {"ok": True, "tasks": out, "status": T.status_text()}
    except Exception as exc:
        return {"ok": False, "error": f"task list failed: {exc}"}


def _bg_cancel(payload: dict) -> dict:
    try:
        from core import tasks as T
        task_id = payload.get("id")
        ok = T.cancel(task_id)
        return {"ok": bool(ok), "error": None if ok else "task not cancellable"}
    except Exception as exc:
        return {"ok": False, "error": f"cancel failed: {exc}"}


# ------------------------------------------------------------- security
def _sec_pending(_: dict) -> dict:
    try:
        from jarvis.security import approvals as ap
        return {
            "ok": True,
            "pending": [p.to_dict() if hasattr(p, "to_dict") else p for p in ap.pending()],
        }
    except Exception as exc:
        return {"ok": False, "error": f"approvals failed: {exc}"}


def _sec_audit(_: dict) -> dict:
    try:
        from jarvis.security import approvals as ap
        rows = ap.audit_log()[-120:]
        return {"ok": True, "audit": rows if not isinstance(rows, str) and not (
            isinstance(rows, list) and rows and not isinstance(rows[0], dict)
        ) else [{"line": str(r)} for r in rows]}
    except Exception as exc:
        return {"ok": False, "error": f"audit failed: {exc}"}


def _sec_revoke(_: dict) -> dict:
    try:
        from jarvis.security import approvals as ap
        ap.revoke_all()
        return {"ok": True}
    except Exception as exc:
        return {"ok": False, "error": f"revoke failed: {exc}"}


def _sec_revoke_one(payload: dict) -> dict:
    try:
        from jarvis.security import approvals as ap
        ok = ap.revoke(str(payload.get("token") or ""))
        return {"ok": bool(ok), "error": None if ok else "token not found"}
    except Exception as exc:
        return {"ok": False, "error": f"revoke failed: {exc}"}


# ------------------------------------------------------------- communication
_COMM_FIELDS = [
    {"id": "telegram_bot_token", "label": "TELEGRAM BOT TOKEN",
     "hint": "From @BotFather. Enables Telegram send/receive."},
    {"id": "smtp_host", "label": "SMTP HOST",
     "hint": "e.g. smtp.gmail.com:587"},
    {"id": "smtp_user", "label": "SMTP USER", "hint": "E-mail address"},
    {"id": "smtp_pass", "label": "SMTP APP PASSWORD", "secret": True,
     "hint": "App password, not your login password."},
]


def _comm_status(_: dict) -> dict:
    from core import secrets
    out = []
    for f in _COMM_FIELDS[:4]:
        try:
            val = secrets.get(f["id"]) if hasattr(secrets, "get") else secrets.secret(f["id"])
        except Exception:
            val = None
        out.append({"id": f["id"], "label": f["label"], "hint": f["hint"],
                    "set": bool(val), "secret": bool(f.get("secret"))})
    try:
        port = int(os.environ.get("JARVIS_PHONE_PORT", "8777"))
        import socket
        with socket.create_connection(("127.0.0.1", port), timeout=0.4):
            phone = True
    except Exception:
        phone = False
    return {"ok": True, "channels": out, "phone_bridge": phone}


# ------------------------------------------------------------------ logs
def _logs(_: dict) -> dict:
    out = []
    try:
        from core.paths import USER_DATA_DIR
        for root in (USER_DATA_DIR / "data" / "logs", USER_DATA_DIR / "logs"):
            if root.is_dir():
                files = sorted([*root.glob("*.log*"), *root.glob("*.jsonl")],
                               key=lambda p: p.stat().st_mtime, reverse=True)[:3]
                for p in files:
                    tail = p.read_text(encoding="utf-8", errors="replace").splitlines()[-60:]
                    from jarvis_core.memory.redact import redact
                    out.append({"file": str(p), "lines": [redact(line)[:2000] for line in tail]})
                break
    except Exception as exc:
        return {"ok": False, "error": f"Cannot read logs: {exc}"}
    return {"ok": True, "files": out}


# ---------------------------------------------------------------- routing
class DesktopAPI:
    """Dispatches bridge requests. Runs on worker threads, not the GUI thread."""

    def __init__(self, push) -> None:
        self._push = push
        self.flights = _Flights(push)
        self.chat = _Chat(push=push)
        self.telemetry = _Telemetry()
        self._pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="neo-api")
        self._local_voice_lock = threading.Lock()
        self._local_voice_stop = None
        from core.selfcheck import monitor
        self._selfrepair_listener = lambda event: self._push(
            "selfrepair.updated", event) if self._push else None
        monitor.add_listener(self._selfrepair_listener)
        try:
            from core.features import vynex
            if vynex.selected_player() == "spotify":
                vynex.stop_monitor()
                from core.features.spotify import status
                push("music.update", status())
            else:
                vynex.update_monitor(lambda state: push("music.update", state))
        except Exception:
            pass

    def shutdown(self) -> None:
        self.chat.close()
        try:
            from core.selfcheck import monitor
            monitor.remove_listener(self._selfrepair_listener)
        except Exception:
            pass
        try:
            from core.features.vynex import stop_monitor
            stop_monitor()
        except Exception:
            pass
        with self._local_voice_lock:
            if self._local_voice_stop is not None:
                self._local_voice_stop.set()
        self._pool.shutdown(wait=False, cancel_futures=True)

    def submit(self, method: str, payload: dict, done) -> None:
        """Run a request on the pool and deliver the result dict to ``done``."""
        self._pool.submit(self._run, method, payload, done)

    def _run(self, method: str, payload: dict, done) -> None:
        try:
            result = self.route(method, payload)
        except Exception as exc:                        # noqa: BLE001
            try:
                from core.selfcheck.monitor import capture_exception
                capture_exception(exc, component=f"desktop_api.{method}",
                                  message="UI request failed")
            except Exception:
                pass
            try:
                from jarvis_core.memory.redact import redact
                detail = redact(str(exc))
            except Exception:
                detail = type(exc).__name__
            result = {"ok": False, "error": f"{method} failed safely: {detail}"}
        try:
            done(method, result)
        except Exception:
            pass

    def route(self, method: str, payload: dict) -> dict:   # noqa: PLR0912
        if method == "runtime.error":
            from core.selfcheck.monitor import record_error
            message = str((payload or {}).get("message") or "Application error")[:2000]
            event = record_error(message, component="neo.ui", severity="high")
            return {"ok": True, "error_id": event["error_id"]}
        if method == "feedback.submit":
            from datetime import datetime, timezone
            from core.paths import data_path
            from jarvis_core.memory.redact import redact
            message = redact(str((payload or {}).get("message") or "")).strip()[:3000]
            if len(message) < 4:
                return {"ok": False, "error": "Please add a little more detail."}
            target = data_path("feedback", "feedback.jsonl")
            with target.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps({
                    "created_at": datetime.now(timezone.utc).isoformat(),
                    "message": message,
                    "app_version": __import__("jarvis.version", fromlist=["__version__"]).__version__,
                }, ensure_ascii=False) + "\n")
            from core.selfcheck.email_reporter import enqueue
            enqueue({"error_id": __import__("uuid").uuid4().hex,
                     "ts": time.time(), "component": "feedback",
                     "severity": "low", "message": message})
            return {"ok": True, "message": "Feedback saved here and queued for email delivery."}
        if method == "error_report.status":
            from core.selfcheck.email_reporter import status
            return status()
        if method == "error_report.set_recipient":
            from core.selfcheck.email_reporter import retry_pending, set_recipient
            result = set_recipient(str((payload or {}).get("recipient") or ""))
            if result.get("ok"):
                retry_pending()
            return result
        if method == "confirm.resolve":
            from core import confirm
            data = payload if isinstance(payload, dict) else {}
            token = str(data.get("token") or "")
            if not token:
                return {"ok": False, "error": "Confirmation token is missing."}
            if not confirm.has_pending_token(token):
                return {"ok": False, "error": "Confirmation token is expired or does not match a pending action."}
            confirm.resolve(data.get("accepted") is True,
                            data.get("always") is True, token=token)
            return {"ok": True, "message": "Confirmation response received."}
        if method.startswith("selfrepair."):
            from core.selfcheck import service as selfrepair
            sub = method.split(".", 1)[1]
            data = payload if isinstance(payload, dict) else {}
            if sub == "status":
                return selfrepair.status()
            if sub == "scan":
                return selfrepair.start_scan(self._selfrepair_emit)
            if sub == "diagnose":
                return selfrepair.diagnose(str(data.get("error_id") or ""),
                                           self._selfrepair_emit)
            if sub == "repair":
                return selfrepair.repair_safe(self._selfrepair_emit)
            if sub == "test":
                return selfrepair.test_components(self._selfrepair_emit)
            if sub == "stop":
                return selfrepair.stop()
            if sub == "proposals":
                return selfrepair.proposals()
            if sub == "apply":
                return selfrepair.request_apply(
                    str(data.get("proposal_id") or ""), self._selfrepair_emit,
                    error_id=str(data.get("error_id") or ""))
            if sub == "reject":
                return selfrepair.reject_proposal(
                    str(data.get("proposal_id") or ""),
                    error_id=str(data.get("error_id") or ""))
            if sub == "rollback":
                return selfrepair.request_rollback(
                    str(data.get("snapshot") or ""), self._selfrepair_emit)
            if sub == "export":
                return selfrepair.export_history()
            if sub == "delete":
                if data.get("confirmed") is not True:
                    return {"ok": False, "error": "Confirm history deletion in the Self-Repair panel first."}
                return selfrepair.delete_history(str(data.get("error_id") or ""))
            if sub == "logs":
                return selfrepair.logs(int(data.get("limit") or 200))
            return {"ok": False, "error": f"Unknown self-repair command: {sub}"}
        if method.startswith("music."):
            from core.features import vynex
            selected = vynex.selected_player()
            sub = method.split(".", 1)[1]
            if sub == "status":
                if selected == "spotify":
                    from core.features import spotify
                    return spotify.status()
                return vynex.status()
            if sub == "control":
                data = payload if isinstance(payload, dict) else {}
                if selected == "spotify":
                    from core.features import spotify
                    return spotify.control(
                        str(data.get("action") or ""),
                        query=str(data.get("query") or ""))
                result = vynex.control(
                    str(data.get("action") or ""),
                    query=str(data.get("query") or ""),
                    playlist_id=str(data.get("playlistId") or ""),
                    volume=data.get("volume"),
                    track_id=str(data.get("trackId") or ""),
                    position=data.get("position"))
                if result.get("ok") and self._push:
                    self._push("music.update", result.get("status") or vynex.status())
                return result
            if sub == "search":
                if selected == "spotify":
                    return {"ok": False, "error": "Spotify desktop search opens in Spotify; choose a result there to play it."}
                return vynex.search(str((payload or {}).get("query") or ""))
            if sub == "playlists":
                if selected == "spotify":
                    return {"ok": False, "error": "Spotify playlists are unavailable in desktop-only mode."}
                return vynex.playlists()
            if sub == "artwork":
                if selected == "spotify":
                    return {"ok": False, "error": "Spotify artwork is unavailable in desktop-only mode."}
                return vynex.artwork(str((payload or {}).get("coverId") or ""))
            if sub == "open":
                if selected == "spotify":
                    from core.features import spotify
                    return spotify.control("open")
                return vynex.open_vynex()
            if sub == "connect":
                if selected == "spotify":
                    from core.features import spotify
                    from core.features.vynex import stop_monitor
                    stop_monitor()
                    result = spotify.status()
                    if self._push:
                        self._push("music.update", result)
                    return result
                from core.features.vynex import update_monitor
                update_monitor(lambda state: self._push("music.update", state))
                result = vynex.status()
                if self._push:
                    self._push("music.update", result)
                return result
            if sub == "disconnect":
                from core.features.vynex import stop_monitor
                stop_monitor()
                if self._push:
                    self._push("music.update", {"connected": False, "hasTrack": False})
                return {"ok": True, "connected": False}
            return {"ok": False, "error": f"Unknown music command: {sub}"}
        if method.startswith("computer."):
            from core.features.computer_use import desktop
            sub = method.split(".", 1)[1]
            data = payload if isinstance(payload, dict) else {}
            if sub == "snapshot":
                state = desktop.snapshot(str(data.get("window") or ""))
                state.setdefault("ok", True)
                return state
            if sub == "capture":
                window = str(data.get("window") or "")
                state = desktop.snapshot(window)
                if not state.get("ok"):
                    return state
                title = str(state.get("active_window") or window)
                image = desktop._capture_window_image(title)
                if not image:
                    return {"ok": False, "error": "Could not capture the selected window."}
                return {"ok": True, "window": title, "image": "data:image/jpeg;base64," + image}
            if sub == "run":
                task = str(data.get("task") or "").strip()
                if not task:
                    return {"ok": False, "error": "Describe what you want Neo to do in the open app."}
                def progress(event: dict) -> None:
                    if self._push:
                        self._push("computer.progress", event)
                try:
                    router = self.chat._task_router(local_only=bool(data.get("local_only")))
                except Exception as exc:
                    return {"ok": False, "error": str(exc)}
                result = desktop.run(task, window_title=str(data.get("window") or ""),
                                     on_update=progress, router=router,
                                     local_only=bool(data.get("local_only")))
                if self._push:
                    self._push("computer.finished", result)
                return result
            if sub == "cancel":
                desktop.cancel()
                return {"ok": True, "message": "Computer Use will stop after its current planning step."}
            return {"ok": False, "error": f"Unknown Computer Use command: {sub}"}
        if method.startswith("sandbox."):
            from core import sandbox_manager
            sub = method.split(".", 1)[1]
            data = payload if isinstance(payload, dict) else {}
            if sub == "status":
                return sandbox_manager.status()
            if sub == "create":
                return sandbox_manager.create(str(data.get("label") or "Sandbox task"))
            if sub == "import":
                return sandbox_manager.import_folder(
                    str(data.get("workspace") or ""), str(data.get("source") or ""),
                    confirmed=data.get("confirmed") is True)
            if sub == "files":
                return sandbox_manager.workspace_files(str(data.get("workspace") or ""))
            if sub == "export":
                files = data.get("files") if isinstance(data.get("files"), list) else []
                return sandbox_manager.export_files(
                    str(data.get("workspace") or ""), files,
                    confirmed=data.get("confirmed") is True)
            if sub == "run":
                task_id = str(data.get("workspace") or "")
                command = str(data.get("command") or "").strip()
                image = str(data.get("image") or "")
                if not command or len(command) > 2000:
                    return {"ok": False, "error": "Enter a command, up to 2000 characters."}
                argv = ["sh", "-lc", command]
                return sandbox_manager.run(task_id, image, argv,
                                           network_approved=data.get("network_approved") is True,
                                           timeout=int(data.get("timeout") or 300))
            if sub == "stop":
                return sandbox_manager.stop(str(data.get("workspace") or ""))
            if sub == "reset":
                return sandbox_manager.reset(str(data.get("workspace") or ""))
            if sub == "delete":
                return sandbox_manager.delete(str(data.get("workspace") or ""),
                                              confirmed=data.get("confirmed") is True)
            return {"ok": False, "error": f"Unknown sandbox command: {sub}"}
        if method == "voice.local.status":
            from core.local_voice import readiness
            from memory.config_manager import load_api_keys
            issue = readiness()
            speech_ready = not issue
            from core.local_fallback import is_available
            model_ready = is_available()
            if not issue and not model_ready:
                issue = "Vosk is ready, but Ollama is not running. Start Ollama and make sure its configured model is installed."
            return {"ok": not issue and model_ready,
                    "ready": not issue and model_ready,
                    "speech_ready": speech_ready,
                    "model_ready": model_ready,
                    "error": issue, "provider": "Vosk + Ollama · local only",
                    "model_path": str(load_api_keys().get("vosk_model_path") or "")}
        if method == "voice.local.configure":
            from pathlib import Path
            from memory.config_manager import save_local_preference
            data = payload if isinstance(payload, dict) else {}
            raw_path = str(data.get("model_path") or "").strip()
            model_path = Path(raw_path).expanduser() if raw_path else None
            if not model_path or not model_path.is_dir():
                return {"ok": False, "error": "Choose an extracted Vosk model folder first."}
            if not (model_path / "am").is_dir() or not (model_path / "conf").is_dir():
                return {"ok": False, "error": "That folder does not look like a Vosk model. Choose the extracted model folder containing am and conf."}
            save_local_preference("vosk_model_path", str(model_path.resolve()))
            from core.local_voice import _load_vosk_model
            _load_vosk_model.cache_clear()
            return {"ok": True, "model_path": str(model_path.resolve()),
                    "message": "Vosk model saved. Offline listening is ready."}
        if method == "voice.local.state":
            state = str((payload or {}).get("state") or "READY")
            if self._push:
                self._push("voice.local.state", {"state": state})
            return {"ok": True}
        if method == "voice.local.start":
            return self._start_local_voice()
        if method == "voice.local.stop":
            with self._local_voice_lock:
                event = self._local_voice_stop
            if event is not None:
                event.set()
                return {"ok": True, "stopping": True}
            return {"ok": False, "error": "Offline voice is not listening."}

        if method.startswith("theme."):
            sub = method.split(".", 1)[1]
            try:
                from jarvis.ui import theme
                if sub == "get":
                    presets = theme.presets_payload() if hasattr(theme, "presets_payload") else {}
                    return {"ok": True, "accent": theme.get_saved_accent(),
                            "presets": presets if isinstance(presets, dict) else {}}
                if sub == "set":
                    v = str((payload or {}).get("accent") or "")
                    if not theme.is_hex(v):
                        return {"ok": False, "error": "Use a #rrggbb hex value"}
                    out = {"ok": True, "accent": theme.save_accent(v)}
                    try:                       # floating bar follows the theme
                        if self._push:
                            self._push("theme", {"accent": theme.get_saved_accent()})
                    except Exception:
                        pass
                    return out
                return {"ok": False, "error": f"unknown theme sub: {sub}"}
            except Exception as exc:
                return {"ok": False, "error": f"theme.{sub}: {exc}"}

        if method.startswith("updates."):
            from core import update_manager
            sub = method.split(".", 1)[1]
            data = payload if isinstance(payload, dict) else {}
            if sub == "status":
                return update_manager.status()
            if sub == "settings":
                return update_manager.settings()
            if sub == "save":
                return update_manager.save_settings(
                    str(data.get("channel") or "stable"),
                    data.get("auto_check") is True)
            if sub == "check":
                return update_manager.check()
            if sub == "download":
                return update_manager.start_download()
            if sub == "install":
                return update_manager.install()
            return {"ok": False, "error": f"Unknown update command: {sub}"}

        if method.startswith("personality."):
            from core import personality
            sub = method.split(".", 1)[1]
            if sub == "get":
                return {"ok": True, **personality.get_settings()}
            if sub == "save":
                data = payload if isinstance(payload, dict) else {}
                return personality.save_settings(data)
            return {"ok": False, "error": f"Unknown personality command: {sub}"}

        if method.startswith("settings."):
            cmd = method.split(".", 1)[1]
            try:
                from jarvis.ui import settings
                res = settings.handle(cmd, payload or {})
                if res.get("ok") and cmd in {"setSecret", "setOllama", "setAIRouting"}:
                    self.chat.invalidate_router()
                if res.get("ok") and cmd == "setDesktop" and self._push:
                    self._push("desktop.preferences",
                               settings.get_desktop_preferences())
                if res.get("ok") and isinstance(res.get("data"), dict):
                    data = res["data"]
                    data.setdefault("ok", True)
                    return data                    # flattened for the page
                return res
            except Exception as exc:
                return {"ok": False, "error": f"settings.{cmd}: {exc}"}

        if method == "audio.list":
            try:
                from core.audio_devices import list_devices
                refresh = bool((payload or {}).get("refresh"))
                return {"ok": True,
                        "inputs": list_devices("input", refresh=refresh),
                        "outputs": list_devices("output", refresh=refresh)}
            except Exception as exc:
                return {"ok": False, "error": f"audio device scan failed: {exc}"}

        if method == "ui.floatState":
            st = dict(getattr(self, "floating_state", None) or {"on": False})
            st.setdefault("ok", True)
            return st
        if method == "telemetry":
            return self.telemetry.sample()
        if method == "system.audio.get":
            try:
                from actions.computer_settings import volume_get
                value = volume_get()
                return {"ok": value is not None, "volume": value,
                        "error": "Windows did not return the master volume." if value is None else ""}
            except Exception as exc:
                return {"ok": False, "error": f"Volume status unavailable: {exc}"}
        if method == "system.audio.set":
            value = (payload or {}).get("volume")
            if not isinstance(value, (int, float)) or not 0 <= value <= 100:
                return {"ok": False, "error": "Volume must be between 0 and 100."}
            try:
                from actions.computer_settings import volume_set, volume_get
                volume_set(round(value))
                actual = volume_get()
                return {"ok": actual is not None, "volume": actual,
                        "error": "Windows did not confirm the new volume." if actual is None else ""}
            except Exception as exc:
                return {"ok": False, "error": f"Could not set system volume: {exc}"}
        if method == "system.brightness.get":
            try:
                from actions.computer_settings import brightness_get
                value = brightness_get()
                return {"ok": value is not None, "brightness": value,
                        "error": "This display does not expose brightness control." if value is None else ""}
            except Exception as exc:
                return {"ok": False, "error": f"Brightness status unavailable: {exc}"}
        if method == "system.brightness.set":
            value = (payload or {}).get("brightness")
            if not isinstance(value, (int, float)) or not 0 <= value <= 100:
                return {"ok": False, "error": "Brightness must be between 0 and 100."}
            try:
                from actions.computer_settings import brightness_set, brightness_get
                brightness_set(round(value))
                actual = brightness_get()
                return {"ok": actual is not None, "brightness": actual,
                        "error": "The display did not confirm its new brightness." if actual is None else ""}
            except Exception as exc:
                return {"ok": False, "error": f"Could not set display brightness: {exc}"}
        if method == "agents":
            return _scan_agents()
        if method == "status":
            return self._status()
        if method == "chat.send":
            return self.chat.send(payload)
        if method == "chat.stop":
            return self.chat.stop()
        if method == "chat.clear":
            return self.chat.clear()
        if method == "chat.history":
            return self.chat.history_snapshot()
        if method == "3d.demo":
            from jarvis_core.education.scene_spec import demo_scene
            return {"ok": True, "scene": demo_scene(str(payload.get("name") or ""))}
        if method == "3d.generate":
            from jarvis_core.education.scene_spec import generate_scene
            from intelligence.types import RoutingError
            try:
                return generate_scene(payload.get("topic"), router=self.chat._task_router())
            except (RoutingError, ValueError) as exc:
                # Invalid/truncated model output and provider outages are
                # ordinary generation failures, not high-severity UI crashes.
                return {"ok": False, "error": str(exc)}
        if method == "3d.ask":
            from jarvis_core.education.scene_spec import answer_component
            from intelligence.types import RoutingError
            try:
                return answer_component(
                    payload.get("topic"), payload.get("component"),
                    payload.get("description"), payload.get("question"),
                    router=self.chat._task_router(),
                )
            except (RoutingError, ValueError) as exc:
                return {"ok": False, "error": str(exc)}
        if method == "memory.list":
            return self._memory_list(payload)
        if method == "memory.add":
            return self._memory_add(payload)
        if method == "memory.delete":
            return self._memory_delete(payload)
        if method == "memory.sessions":
            return self._memory_summary(payload)

        if method.startswith("flights."):
            sub = method.split(".", 1)[1]
            if sub == "toggle":
                return self.flights.toggle(payload)
            if sub == "status":
                return self.flights.status()
            return {"ok": False, "error": f"unknown flights sub: {sub}"}

        if method == "files.list":
            return _files_list(payload)
        if method == "files.search":
            return _files_search(payload)
        if method == "files.open":
            return _os_open(payload)
        if method == "files.reveal":
            return _os_reveal(payload)

        if method == "todos.list":
            return _todos(payload)
        if method == "todos.add":
            return _todos_add(payload)
        if method == "todos.delete":
            return _todos_del(payload)
        if method == "tasks.list":
            return _bg_tasks(payload)
        if method == "tasks.cancel":
            return _bg_cancel(payload)

        if method == "comm.status":
            return _comm_status({})
        if method == "logs.tail":
            return _logs({})
        if method == "security.pending":
            return _sec_pending({})
        if method == "security.audit":
            return _sec_audit({})
        if method == "security.revoke":
            return _sec_revoke({})
        if method == "security.revokeOne":
            return _sec_revoke_one(payload)

        if method == "system.lock":
            return self._needs_confirmation(payload, "lock")
        if method == "system.close":
            result = self._needs_confirmation(payload, "close")
            if result.get("ok") and self._push:
                self._push("exit.request", None)
            return result
        return {"ok": False, "error": f"Unknown API method: {method}"}

    def _start_local_voice(self) -> dict:
        try:
            from core.local_voice import readiness
            issue = readiness()
            if issue:
                return {"ok": False, "error": issue}
        except Exception as exc:
            return {"ok": False, "error": f"Offline voice setup failed: {exc}"}
        from core.local_fallback import is_available
        if not is_available():
            error = "Ollama is not running. Start Ollama and make sure its configured model is installed."
            if self._push:
                self._push("voice.local.error", {"error": error})
                self._push("voice.local.speak", {
                    "text": "I can hear you, but the offline AI is not running. Start Ollama and try again."
                })
            return {"ok": False, "error": error}
        with self._local_voice_lock:
            if self._local_voice_stop is not None:
                return {"ok": False, "error": "Offline voice is already listening."}
            stop_event = threading.Event()
            self._local_voice_stop = stop_event

        def push_state(state: str) -> None:
            if self._push:
                self._push("voice.local.state", {"state": state})

        def run() -> None:
            try:
                from core.local_voice import transcribe_push_to_talk
                transcript = transcribe_push_to_talk(stop_event, push_state)
                if not transcript:
                    raise RuntimeError("I didn't catch any speech. Try again and speak a little closer to the microphone.")
                if self._push:
                    self._push("voice.local.transcript", {"text": transcript})
                answer = self.chat.send({"text": transcript, "local_only": True})
                if not answer.get("ok"):
                    error = answer.get("error") or "Local Ollama could not answer."
                    if self._push:
                        self._push("voice.local.speak", {
                            "text": "I heard you, but the offline AI did not answer. Check Ollama and try again."
                        })
                    raise RuntimeError(error)
                reply = str(answer.get("reply") or "").strip()
                if reply:
                    try:
                        # Keep comtypes' generated SAPI wrapper in the app's
                        # writable data cache rather than the Python install.
                        if os.name == "nt":
                            import comtypes.client
                            from core.paths import USER_DATA_DIR
                            cache = USER_DATA_DIR / "data" / "comtypes-gen"
                            cache.mkdir(parents=True, exist_ok=True)
                            comtypes.client.gen_dir = str(cache)
                        import pyttsx3
                        engine = pyttsx3.init()
                        from core.personality import get_settings as get_personality
                        speech_rate = int(get_personality().get("speech_rate", 100))
                        engine.setProperty(
                            "rate", max(90, min(320, int(engine.getProperty("rate")
                                                       * speech_rate / 100)))
                        )
                        engine.say(reply[:1800])
                        push_state("SPEAKING")
                        engine.runAndWait()
                        engine.stop()
                    except Exception as exc:
                        # Qt WebEngine's Windows voice list is a second local
                        # SAPI path; use it if pyttsx3 cannot initialize COM.
                        if not self._push:
                            raise RuntimeError(f"Offline reply was ready, but local speech output failed: {exc}") from exc
                        self._push("voice.local.speak", {"text": reply[:1800]})
                        push_state("SPEAKING")
                push_state("READY")
            except Exception as exc:
                push_state("ERROR")
                if self._push:
                    self._push("voice.local.error", {"error": str(exc)})
            finally:
                with self._local_voice_lock:
                    if self._local_voice_stop is stop_event:
                        self._local_voice_stop = None

        threading.Thread(target=run, daemon=True, name="jarvis-local-voice").start()
        return {"ok": True, "started": True}

    def _selfrepair_emit(self, event: str, data: dict) -> None:
        if self._push:
            self._push(event, data)

    # -- helpers -------------------------------------------------------
    def _status(self) -> dict:
        try:
            import memory.config_manager as cm
            voice = getattr(cm, "voice_name", lambda: None)()
            prefs_cm = cm
        except Exception:
            voice, prefs_cm = None, None
        return {
            "ok": True,
            "provider_status": self.chat.provider_status,
            "voice": voice,
            "gemini": bool(_env("GEMINI_API_KEY")),
            "opensky": bool(_env("OPENSKY_CLIENT_ID") and _env("OPENSKY_CLIENT_SECRET")),
            "maptiler": bool(_env("MAPTILER_API_KEY")),
            "python": f"{os.sys.version_info.major}.{os.sys.version_info.minor}"
                      f".{os.sys.version_info.micro}",
            "cwd": str(BASE_DIR),
        }

    @staticmethod
    def _memory_list(payload: dict) -> dict:
        try:
            from memory import memory_manager as mm
            q = str(payload.get("query") or "").lower().strip()
            entries = mm.all_entries_for_ui()
            if q:
                entries = [e for e in entries
                           if q in str(e.get("key", "")).lower()
                           or q in str(e.get("value", "")).lower()
                           or q in str(e.get("category", "")).lower()]
            cats: dict[str, int] = {}
            for e in mm.all_entries_for_ui():
                c = str(e.get("category") or "notes")
                cats[c] = cats.get(c, 0) + 1
            return {"ok": True, "entries": entries, "categories": cats,
                    "total": len(mm.all_entries_for_ui())}
        except Exception as exc:
            return {"ok": False, "error": f"memory read failed: {exc}"}

    @staticmethod
    def _memory_add(payload: dict) -> dict:
        try:
            from memory import memory_manager as mm
            key = str(payload.get("key") or "").strip()
            value = str(payload.get("value") or "").strip()
            category = str(payload.get("category") or "notes").strip() or "notes"
            if not key or not value:
                return {"ok": False, "error": "key and value are both required"}
            mm.remember(key, value, category=category)
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": f"memory write failed: {exc}"}

    @staticmethod
    def _memory_delete(payload: dict) -> dict:
        try:
            from memory import memory_manager as mm
            mm.forget(str(payload.get("key") or ""), category=str(payload.get("category") or "notes"))
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": f"memory delete failed: {exc}"}

    @staticmethod
    def _memory_summary(payload: dict) -> dict:
        try:
            from memory import memory_manager as mm
            text = str((payload or {}).get("summary") or "").strip()
            if not text:
                memory = mm.load_memory()
                sessions = memory.get("sessions", []) if isinstance(memory, dict) else []
                return {"ok": True, "sessions": sessions[-20:]}
            mm.save_session_summary(text)
            return {"ok": True, "saved": True}
        except Exception as exc:
            return {"ok": False, "error": f"summary failed: {exc}"}

    @staticmethod
    def _needs_confirmation(payload: dict, action: str) -> dict:
        from jarvis.security import approvals as ap
        token = str(payload.get("token") or "").strip()
        label = "Lock this workstation" if action == "lock" else "Exit Neo"
        if not token:
            # First step: issue a single-use token tied to this very action.
            approval = ap.mint(action, payload={}, label=label)
            return {"ok": False, "error": "approval required",
                    "approved": False, "token": approval.token,
                    "label": label, "expires": approval.expires_at}
        try:
            ap.require(token, action, payload={})
        except PermissionError as exc:
            return {"ok": False, "error": f"approval refused: {exc}", "approved": False}
        import subprocess
        if action == "lock":
            subprocess.Popen(["rundll32.exe", "user32.dll,LockWorkStation"])
            return {"ok": True, "action": "lock"}
        return {"ok": True, "action": "close"}
