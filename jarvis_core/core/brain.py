"""The JARVIS Brain — independent orchestration around optional AI models.

THE TURN, IN ORDER

    1. Intent        rules (jarvis_core.core.intents) — offline, microseconds
    2. Tool          if an intent matched, run the tool directly through the
                     registry (which enforces the safety level)
    3. Model         only if no tool answered: the intelligence router picks a
                     provider by privacy / complexity / cost / availability
    4. Recovery      a failed step is classified and answered honestly
    5. Memory        the exchange, the tool run and the events are persisted

WHY JARVIS OWNS PLANNING AND THE MODEL DOES NOT
    The model is an intelligence provider, not the operating system. It can
    answer questions and, through the Developer agent, propose code. It cannot
    run a tool, choose a safety level, mint an approval or write memory on its
    own terms. If every provider is down, steps 1–2 still work, which is what
    "works offline for supported tasks" means concretely.

WHAT IT NEVER DOES
    * Fabricate an answer when a provider failed. It says what failed, and what
      still works.
    * Replace a tool result with a model's paraphrase. If a tool answered, that
      answer is the reply.
    * Retry a paid call silently. One attempt per candidate, then report.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from jarvis_core.core import intents
from jarvis_core.core.catalogue import build as build_catalogue
from jarvis_core.core.decision import routing_for
from jarvis_core.core.recovery import Failure, fallback_advice, from_result
from jarvis_core.core.registry import ToolRegistry, ToolResult
from jarvis_core.memory.store import MemoryStore

PROJECT_ROOT = Path(__file__).resolve().parents[2]
IDENTITY = (
    "You are JARVIS, an independent desktop AI assistant running on the user's "
    "Windows PC. You can inspect and manage this computer through tools that the "
    "JARVIS core executes under its own safety policy. Be concise, precise and "
    "honest. Answer in the language the user writes in. Never claim to have done "
    "something you did not do, and never invent system values — if you do not know "
    "a number, say so or say which tool would measure it."
)


def _load_soul() -> str:
    """The user's standing instructions (SOUL.md), if present. Never required."""
    try:
        from core.paths import RESOURCE_ROOT, USER_DATA_DIR
        for path in (USER_DATA_DIR / "SOUL.md", RESOURCE_ROOT / "SOUL.md"):
            if path.is_file():
                return path.read_text(encoding="utf-8").strip()
        return ""
    except Exception:
        return ""


@dataclass
class Turn:
    """Everything that happened for one user message."""

    text: str
    reply: str
    source: str = ""                  # "tool:name" | "model:provider/model" | "offline"
    session: str = ""
    intent: dict[str, Any] | None = None
    tool: dict[str, Any] | None = None
    failure: Failure | None = None
    needs_approval: bool = False
    approval_token: Optional[str] = None
    provider: str = ""
    model: str = ""
    cost_usd: float = 0.0
    ms: int = 0
    candidates: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"text": self.text, "reply": self.reply, "source": self.source,
                "session": self.session, "intent": self.intent, "tool": self.tool,
                "failure": self.failure.to_dict() if self.failure else None,
                "needs_approval": self.needs_approval,
                "approval_token": self.approval_token, "provider": self.provider,
                "model": self.model, "cost_usd": self.cost_usd, "ms": self.ms,
                "candidates": self.candidates}


class Brain:
    """The orchestrator. One instance per process; safe to call from workers."""

    def __init__(self, *, store: Optional[MemoryStore] = None,
                 registry: Optional[ToolRegistry] = None,
                 router: Any = None, offline_only: bool = False) -> None:
        self.store = store or MemoryStore()
        self.registry = registry or build_catalogue(store=self.store)
        self._router = router
        self.offline_only = bool(offline_only)
        self.soul = _load_soul()

    # ── model access ──────────────────────────────────────────────────────
    @property
    def router(self):
        if self._router is None:
            from intelligence.router import ModelRouter
            self._router = ModelRouter()
        return self._router

    def _system_prompt(self) -> str:
        from core.personality import apply as apply_personality
        blocks = [apply_personality(IDENTITY)]
        if self.soul:
            blocks.append("[USER STANDING INSTRUCTIONS]\n" + self.soul)
        facts = self.store.facts_prompt_block()
        if facts:
            blocks.append(facts)
        catalogue = self.registry.prompt_catalogue()
        if catalogue:
            blocks.append(
                "[TOOLS YOU CAN ASK JARVIS TO RUN]\n"
                "You cannot execute tools yourself. If the answer needs live data, say "
                "which tool to run and why; the JARVIS core runs it and reports back.\n"
                + catalogue)
        return "\n\n".join(blocks)

    # ── the public entry point ────────────────────────────────────────────
    def ask(self, text: str, *, session: str = "", images: tuple[str, ...] = (),
            allow_model: bool = True) -> Turn:
        started = time.perf_counter()
        message = (text or "").strip()
        session = session or uuid.uuid4().hex[:10]
        turn = Turn(text=message, reply="", session=session)
        if not message and not images:
            turn.reply = "Ask me anything — or try 'system status'."
            turn.source = "offline"
            return turn

        self.store.add_turn(session, "user", message or "[screenshot]")

        # 1+2 — a tool, if a rule recognised the request
        intent = None if images else intents.detect(message)
        if intent is not None:
            turn.intent = intent.to_dict()
            result = self.registry.execute(intent.tool, intent.args)
            turn.tool = result.to_dict()
            self.store.record_tool_run(intent.tool, intent.args, ok=result.ok,
                                       level=int(result.level), result=result.text,
                                       error=result.error, ms=result.ms)
            if result.ok:
                turn.reply = result.text or "(done)"
                turn.source = f"tool:{intent.tool}"
                turn.ms = int((time.perf_counter() - started) * 1000)
                self._keep_going(turn, result)
                return turn
            if result.needs_approval:
                turn.needs_approval = True
                turn.approval_token = _mint(intent.tool, intent.args)
                turn.reply = (f"{result.error}. I can do it if you approve — the "
                              "confirmation card is ready.")
                turn.source = f"tool:{intent.tool}"
                turn.ms = int((time.perf_counter() - started) * 1000)
                return turn
            turn.failure = from_result(result)
            # A failed tool does NOT block a model answer: the model can explain
            # the error. It remains recorded so the reply is never a bare failure.

        # 3 — the model
        if allow_model and not self.offline_only:
            outcome = self._ask_model(message, session, images)
            if outcome is not None:
                turn.reply, turn.provider, turn.model = outcome
                turn.source = f"model:{turn.provider}/{turn.model}"
                turn.ms = int((time.perf_counter() - started) * 1000)
                self._keep_going(turn, None)
                return turn

        # 4 — degrade honestly
        if turn.failure is not None:
            turn.reply = fallback_advice(turn.failure)
        elif self.offline_only:
            turn.reply = ("I am in offline mode, and that request needs a model. "
                          "Offline I can still report status, disk, cleanup, startup, "
                          "security and health — try 'system status'.")
        else:
            turn.reply = self._routing_error_text()
        turn.source = turn.source or "offline"
        turn.ms = int((time.perf_counter() - started) * 1000)
        self._keep_going(turn, None)
        return turn

    def _keep_going(self, turn: Turn, tool_result: Optional[ToolResult]) -> None:
        """Persist the exchange and the activity event for the UI feed."""
        self.store.add_turn(turn.session, "assistant", turn.reply,
                            provider=turn.provider, model=turn.model)
        kind = "tool" if turn.source.startswith("tool") else (
            "model" if turn.source.startswith("model") else "system")
        self.store.log(kind, f"{turn.text[:80]} → {turn.source or 'offline'}",
                       detail=(tool_result.error if tool_result and tool_result.error else ""))

    # ── model path ────────────────────────────────────────────────────────
    def _ask_model(self, message: str, session: str,
                   images: tuple[str, ...]) -> Optional[tuple[str, str, str]]:
        try:
            from intelligence.types import ChatRequest, Message, RoutingError
        except Exception as exc:
            self.store.log("system", f"intelligence unavailable: {exc}")
            return None

        policy = routing_for(message, screen=bool(images))
        history = [m for m in self.store.history(session, limit=20)
                   if m["role"] in ("user", "assistant")][:-1]      # drop this turn
        messages = tuple(Message("user" if m["role"] == "user" else "assistant",
                                 m["content"]) for m in history) + \
            (Message("user", message or "Describe this screenshot and what I should do."),)
        request = ChatRequest(messages=messages, system=self._system_prompt(),
                              needs=policy["needs"], privacy=policy["privacy"],
                              complexity=policy["complexity"], max_tokens=1200,
                              images=tuple(images))
        try:
            result = self.router.complete(request)
        except RoutingError as exc:
            self._last_routing_error = str(exc)
            self.store.log("system", "no model could answer", detail=str(exc)[:300])
            return None
        except Exception as exc:
            self._last_routing_error = f"{type(exc).__name__}: {exc}"
            self.store.log("system", "model call failed", detail=self._last_routing_error[:300])
            return None
        return result.text, result.provider, result.model

    def _routing_error_text(self) -> str:
        detail = getattr(self, "_last_routing_error", "")
        tail = f" ({detail[:200]})" if detail else ""
        return ("No AI provider could answer that right now" + tail + ". "
                "Local tools still work offline: ask for system status, disk space, "
                "duplicates, cleanup preview, startup apps, security or PC health.")

    # ── introspection used by the UI and the tests ────────────────────────
    def capabilities(self) -> dict[str, Any]:
        specs = self.registry.specs()
        by_cat: dict[str, int] = {}
        available = 0
        for spec in specs:
            by_cat[spec.category] = by_cat.get(spec.category, 0) + 1
            if spec.available()[0]:
                available += 1
        return {"tools": len(specs), "available": available, "by_category": by_cat,
                "offline_intents": len(intents.catalogue()),
                "offline_only": self.offline_only,
                "models": [p.id for p in getattr(self.router.settings, "providers", [])]}

    def run_tool(self, name: str, args: dict[str, Any] | None = None, *,
                 token: str = "") -> ToolResult:
        """Direct tool execution for the UI (bypasses intent detection only)."""
        result = self.registry.execute(name, args or {}, token=token)
        self.store.record_tool_run(name, args or {}, ok=result.ok, level=int(result.level),
                                   result=result.text, error=result.error, ms=result.ms)
        return result


def _mint(tool: str, args: dict[str, Any]) -> Optional[str]:
    try:
        from jarvis.security import approvals
        return approvals.mint(tool, args, label=f"Run {tool.replace('_', ' ')}").token
    except Exception:
        return None
