"""JARVIS intelligence layer — one API over every model provider.

    from intelligence import ModelRouter, ChatRequest, Message

    router = ModelRouter()
    result = router.complete(ChatRequest(
        messages=(Message("user", "summarise this log"),),
        privacy="prefer_local",
    ))
    print(result.text, result.provider, result.model)

The router is deterministic and the ledger is append-only; see router.py for the
decision rule and usage.py for what is stored.
"""

from intelligence.config import Settings, load_settings
from intelligence.providers import (
    AnthropicProvider,
    GeminiProvider,
    OllamaProvider,
    OpenAICompatibleProvider,
    Provider,
)
from intelligence.router import Candidate, Exclusion, ModelRouter
from intelligence.types import (
    CAPABILITIES,
    ChatRequest,
    ChatResult,
    Health,
    Message,
    ModelSpec,
    ProviderError,
    RoutingError,
    Usage,
    coerce_messages,
)
from intelligence.usage import Totals, UsageLedger, estimate_tokens

__all__ = [
    "CAPABILITIES", "AnthropicProvider", "Candidate", "ChatRequest", "ChatResult",
    "Exclusion", "GeminiProvider", "Health", "Message", "ModelRouter", "ModelSpec",
    "OllamaProvider", "OpenAICompatibleProvider", "Provider", "ProviderError",
    "RoutingError", "Settings", "Totals", "Usage", "UsageLedger", "coerce_messages",
    "estimate_tokens", "load_settings",
]

DEFAULT_NEEDS = frozenset({"chat"})


def ask(prompt: str, *, system: str = "", history=(), privacy: str = "any",
        complexity: str = "medium", needs: frozenset[str] = DEFAULT_NEEDS,
        max_tokens: int = 1024, temperature: float = 0.2,
        router: ModelRouter | None = None) -> str:
    """One question, one routed answer, as text. Raises RoutingError if none.

    Convenience only: callers that need provider/model/cost use ModelRouter
    directly. This exists so small features do not re-invent the request shape.
    """
    messages = coerce_messages(history) + (Message("user", prompt),)
    request = ChatRequest(messages=messages, system=system, privacy=privacy,
                          complexity=complexity, needs=needs,
                          max_tokens=max_tokens, temperature=temperature)
    return (router or ModelRouter()).complete(request).text
