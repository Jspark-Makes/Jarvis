"""The shapes every intelligence provider speaks.

WHY A SHARED SHAPE

    JARVIS already talks to Gemini (Live voice + core/llm.py), OpenRouter
    (coding_client), and a local Ollama/OpenAI-compatible server
    (llm_client / local_fallback). Each call site carries its own request and
    response plumbing, so "add Anthropic" or "prefer a local model for private
    tasks" means editing every call site.

    This module is the one vocabulary they can share. It is deliberately small:
    a message, a request, a result, a usage count, a health answer. No Qt, no
    network, nothing that needs a running app to import — the router and the
    providers can be tested in isolation.

WHAT IT IS NOT

    It is not a chat framework. There is no agent graph or retries-everywhere.
    Streaming belongs to provider adapters, while retries and fallback belong to
    the router, which is the only component that knows which alternatives exist.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Literal, Mapping

Role = Literal["user", "assistant"]

# Capability tags a request can demand and a model can declare. Strings, not an
# Enum, so config files can name them without importing this module.
CAPABILITIES = frozenset({"chat", "tools", "vision", "json", "reasoning"})

# Privacy intents, weakest first. "local_only" is a hard filter, never a hint.
PRIVACY = frozenset({"any", "prefer_local", "local_only"})

COMPLEXITY = frozenset({"low", "medium", "high"})


@dataclass(frozen=True)
class Message:
    """One turn. `content` is text; vision requests name image paths separately."""

    role: Role
    content: str


@dataclass(frozen=True)
class ChatRequest:
    """What the caller wants, and what it is willing to accept.

    `needs` is a hard filter: a model without every capability in it is not a
    candidate. `privacy` is hard only for local_only; prefer_local merely ranks
    local models first. `max_cost_usd` filters on the *estimated* cost of the
    request, not on the provider's price list, so a small local model is never
    rejected for being "free".
    """

    messages: tuple[Message, ...]
    system: str = ""
    temperature: float = 0.2
    max_tokens: int = 1024
    needs: frozenset[str] = frozenset({"chat"})
    privacy: str = "any"
    complexity: str = "medium"
    max_cost_usd: float | None = None
    # Optional callable tools, shared by the provider adapters but executed by
    # the trusted application dispatcher, never by the model itself.
    tools: tuple[Mapping[str, object], ...] = ()
    # Optional image paths for vision models. Adapters that cannot see will not
    # be chosen when this is non-empty (vision is added to `needs` by the router).
    images: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.privacy not in PRIVACY:
            raise ValueError(f"unknown privacy intent: {self.privacy!r}")
        if self.complexity not in COMPLEXITY:
            raise ValueError(f"unknown complexity: {self.complexity!r}")
        unknown = self.needs - CAPABILITIES
        if unknown:
            raise ValueError(f"unknown capabilities: {sorted(unknown)}")
        if self.images and "vision" not in self.needs:
            object.__setattr__(self, "needs", self.needs | {"vision"})
        if self.tools and "tools" not in self.needs:
            object.__setattr__(self, "needs", self.needs | {"tools"})

    def prompt_text(self) -> str:
        """Everything the model will read, for token estimation only."""
        parts = [self.system] if self.system else []
        parts.extend(m.content for m in self.messages)
        return "\n".join(parts)


@dataclass(frozen=True)
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


@dataclass(frozen=True)
class ChatResult:
    """A real answer plus enough metadata to price and audit it."""

    text: str
    provider: str
    model: str
    usage: Usage = field(default_factory=Usage)
    latency_s: float = 0.0
    cost_usd: float = 0.0
    tool_calls: tuple[dict, ...] = ()


@dataclass(frozen=True)
class Health:
    """Connection test result. `detail` must be human-readable and honest."""

    ok: bool
    detail: str
    models: tuple[str, ...] = ()


@dataclass(frozen=True)
class ModelSpec:
    """A model we are allowed to call, and what it costs.

    Prices are USD per 1M tokens, taken from the provider's public list price at
    the time of writing and overridable in config/intelligence.json. They are
    estimates: a provider may reprice without notice, and the ledger always
    stores what it *estimated*, not what was billed.
    """

    name: str
    capabilities: frozenset[str] = frozenset({"chat"})
    input_per_mtok: float = 0.0
    output_per_mtok: float = 0.0
    context_tokens: int = 0

    def estimate_cost(self, prompt_tokens: int, completion_tokens: int) -> float:
        return (prompt_tokens * self.input_per_mtok
                + completion_tokens * self.output_per_mtok) / 1_000_000


class ProviderError(RuntimeError):
    """Any provider-side failure, normalized so the router can fall through."""

    def __init__(self, provider: str, message: str, status: int | None = None) -> None:
        super().__init__(f"{provider}: {message}")
        self.provider = provider
        self.detail = message
        self.status = status


class RoutingError(RuntimeError):
    """No candidate could serve the request. Carries every attempt's reason."""

    def __init__(self, message: str, attempts: Iterable[tuple[str, str]] = ()) -> None:
        super().__init__(message)
        self.attempts = tuple(attempts)


def text_of(messages: Iterable[Message]) -> str:
    return "\n".join(m.content for m in messages)


def coerce_messages(raw: Iterable[Mapping[str, str] | Message]) -> tuple[Message, ...]:
    """Accept either Messages or plain {"role","content"} dicts.

    Call sites already have history as dicts (the Live session keeps them that
    way), and forcing a conversion at every boundary invites copy-paste bugs.
    """
    out: list[Message] = []
    for item in raw:
        if isinstance(item, Message):
            out.append(item)
            continue
        role = str(item.get("role", "user"))
        if role not in ("user", "assistant"):
            role = "user"
        out.append(Message(role=role, content=str(item.get("content", ""))))
    return tuple(out)
