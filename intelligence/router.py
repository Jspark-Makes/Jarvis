"""The model router: deterministic selection, honest fallback, auditable results.

THE PROBLEM IT SOLVES

    JARVIS has a working Gemini path, a local Ollama fallback and an OpenRouter
    coding client, but nothing decides *which* to use for a given task. The
    decision was made by whichever module the call site imported. That is not a
    router, it is three hard-coded opinions.

THE DECISION RULE (read this before changing the sort key)

    Hard filters, in order:
        1. the provider is configured (key / local URL),
        2. the model declares every capability the request needs,
        3. `privacy == "local_only"` admits local providers only,
        4. an estimated cost above `max_cost_usd` is rejected,
        5. a prompt larger than the model's declared context is rejected.

    Then a *lexicographic* sort — no weights, no magic scores, so a surprising
    choice can always be explained line by line:
        * privacy "prefer_local"  → local first, then configured priority,
        * complexity "low"        → free models first, then cost, then priority,
        * everything else         → configured priority, then (high complexity)
                                    models that declare "reasoning", then cost.

    Priority comes from config/intelligence.json (`priority`), defaulting to
    the order in intelligence/config.py.

FALLBACK

    A ProviderError moves to the next candidate; every attempt — success or
    failure — is written to the ledger. If every candidate fails the router
    raises RoutingError carrying each provider's own message, which is what the
    UI shows. It never invents an answer and never silently retries a paid call.

NOT IN THIS MODULE

    Tool execution (the existing dispatch owns that) and provider discovery
    (the adapters do it). Streaming uses the same candidate plan and fallback
    contract as `complete`.
"""

from __future__ import annotations

import threading
import re
from dataclasses import dataclass
from typing import Callable, Iterable, Optional

from intelligence.config import Settings, load_settings
from intelligence.providers import Provider
from intelligence.types import (
    ChatRequest,
    ChatResult,
    ModelSpec,
    ProviderError,
    RoutingError,
)


def _provider_unavailable(exc: ProviderError) -> bool:
    """Whether another model on this provider would repeat the same outage."""
    detail = str(exc.detail or exc).casefold()
    if exc.status is not None and 500 <= exc.status < 600:
        return True
    return any(marker in detail for marker in (
        "deadline_exceeded", "deadline expired", "timed out", "timeout",
        "http 5", "http error 5", " 503", " 504", " 429",
        "wsarecv", "connection reset", "connection aborted",
        "remote end closed", "broken pipe", "incomplete read",
    ))
from intelligence.usage import UsageLedger, estimate_tokens


@dataclass(frozen=True)
class Candidate:
    provider: Provider
    model: str
    spec: ModelSpec
    estimate_usd: float

    @property
    def label(self) -> str:
        return f"{self.provider.id}/{self.model}"


@dataclass(frozen=True)
class Exclusion:
    label: str
    reason: str


class ModelRouter:
    def __init__(self, settings: Optional[Settings] = None,
                 ledger: Optional[UsageLedger] = None,
                 providers: Optional[Iterable[Provider]] = None) -> None:
        self.settings = settings or load_settings()
        if providers is not None:
            self._providers = tuple(providers)
        else:
            self._providers = self.settings.providers
        self.ledger = ledger
        self._priority = {pid: index
                          for index, pid in enumerate(self.settings.priority)}

    # ── planning ───────────────────────────────────────────────────────────
    def plan(self, request: ChatRequest) -> tuple[list[Candidate], list[Exclusion]]:
        """Every viable candidate in order, plus why each rejection happened."""
        chosen: list[Candidate] = []
        excluded: list[Exclusion] = []
        prompt_tokens = estimate_tokens(request.prompt_text())

        for provider in self._ordered():
            if not provider.configured:
                excluded.append(Exclusion(provider.id, "not configured"))
                continue
            if request.privacy == "local_only" and provider.kind != "local":
                excluded.append(Exclusion(provider.id, "privacy is local_only"))
                continue

            try:
                models = provider.candidate_models()
            except Exception as exc:           # discovery failed: provider unusable
                excluded.append(Exclusion(provider.id, f"model list failed: {exc}"))
                continue

            if not models:
                excluded.append(Exclusion(provider.id, "no model configured or listed"))
                continue

            for model in models:
                spec = provider.spec_for(model)
                missing = request.needs - spec.capabilities
                if missing:
                    excluded.append(Exclusion(f"{provider.id}/{model}",
                                              f"lacks {sorted(missing)}"))
                    continue
                if spec.context_tokens and prompt_tokens > spec.context_tokens:
                    excluded.append(Exclusion(
                        f"{provider.id}/{model}",
                        f"prompt ~{prompt_tokens} tokens > {spec.context_tokens} context"))
                    continue
                estimate = spec.estimate_cost(prompt_tokens, request.max_tokens)
                if request.max_cost_usd is not None and estimate > request.max_cost_usd:
                    excluded.append(Exclusion(
                        f"{provider.id}/{model}",
                        f"estimated ${estimate:.4f} > ${request.max_cost_usd:.4f}"))
                    continue
                chosen.append(Candidate(provider, model, spec, estimate))

        chosen.sort(key=lambda c: self._sort_key(c, request))
        return chosen, excluded

    def _ordered(self) -> list[Provider]:
        order = {pid: index for index, pid in enumerate(self.settings.priority)}
        return sorted(self._providers, key=lambda p: order.get(p.id, len(order)))

    def _sort_key(self, candidate: Candidate, request: ChatRequest) -> tuple:
        priority = self._priority.get(candidate.provider.id, len(self._priority))
        local_first = 0 if candidate.provider.kind == "local" else 1
        free = 0 if candidate.estimate_usd == 0 else 1

        if request.privacy == "prefer_local":
            return (local_first, priority, candidate.estimate_usd, candidate.model)
        if request.complexity == "low":
            return (free, candidate.estimate_usd, priority, candidate.model)
        reasoning = 0 if "reasoning" in candidate.spec.capabilities else 1
        if request.complexity == "high":
            return (priority, reasoning, candidate.estimate_usd, candidate.model)
        return (priority, candidate.estimate_usd, candidate.model)

    # ── execution ──────────────────────────────────────────────────────────
    def complete(self, request: ChatRequest) -> ChatResult:
        candidates, excluded = self.plan(request)
        if not candidates:
            detail = "; ".join(f"{e.label}: {e.reason}" for e in excluded[:6])
            raise RoutingError(
                "no configured model can serve this request"
                + (f" ({detail})" if detail else ""),
                attempts=[(e.label, e.reason) for e in excluded])

        attempts: list[tuple[str, str]] = []
        unavailable: set[str] = set()
        for candidate in candidates:
            # A transient server deadline applies to the provider endpoint,
            # not just this model. Don't spend the rest of the request cycling
            # through the same overloaded Gemini deployment; move to the next
            # configured provider (often local Ollama) immediately.
            if candidate.provider.id in unavailable:
                continue
            try:
                result = candidate.provider.complete(request, candidate.model)
            except ProviderError as exc:
                self._record_failure(candidate, exc)
                attempts.append((candidate.label, exc.detail))
                if _provider_unavailable(exc):
                    unavailable.add(candidate.provider.id)
                continue
            except Exception as exc:           # an adapter bug must not kill the app
                self._record_failure(candidate, exc)
                attempts.append((candidate.label, f"{type(exc).__name__}: {exc}"))
                continue

            self._record_success(candidate, result)
            return result

        detail = "; ".join(f"{label}: {reason}" for label, reason in attempts)
        raise RoutingError("every candidate failed" + (f" ({detail})" if detail else ""),
                           attempts=attempts)

    def stream(self, request: ChatRequest, on_token: Callable[[str], None],
               stop_event: Optional[threading.Event] = None,
               on_provider: Optional[Callable[[str, str], None]] = None) -> ChatResult:
        """Stream from the first viable provider and fall through on failure."""
        candidates, excluded = self.plan(request)
        if not candidates:
            detail = "; ".join(f"{e.label}: {e.reason}" for e in excluded[:6])
            raise RoutingError(
                "no configured model can serve this request"
                + (f" ({detail})" if detail else ""),
                attempts=[(e.label, e.reason) for e in excluded])

        attempts: list[tuple[str, str]] = []
        unavailable: set[str] = set()
        for candidate in candidates:
            if candidate.provider.id in unavailable:
                continue
            if stop_event and stop_event.is_set():
                break
            if on_provider:
                on_provider(candidate.provider.id, candidate.model)
            try:
                result = candidate.provider.stream(
                    request, candidate.model, on_token, stop_event)
            except ProviderError as exc:
                self._record_failure(candidate, exc)
                attempts.append((candidate.label, exc.detail))
                if _provider_unavailable(exc):
                    unavailable.add(candidate.provider.id)
                if stop_event and stop_event.is_set():
                    break
                continue
            except Exception as exc:
                self._record_failure(candidate, exc)
                attempts.append((candidate.label,
                                 f"{type(exc).__name__}: {exc}"))
                if stop_event and stop_event.is_set():
                    break
                continue

            self._record_success(candidate, result)
            return result

        if stop_event and stop_event.is_set():
            return ChatResult(text="", provider="", model="")
        detail = "; ".join(f"{label}: {reason}" for label, reason in attempts)
        raise RoutingError("every candidate failed" + (f" ({detail})" if detail else ""),
                           attempts=attempts)

    def _ledger(self) -> Optional[UsageLedger]:
        if self.ledger is None:
            try:
                self.ledger = UsageLedger()
            except Exception:
                return None
        return self.ledger

    def _record_success(self, candidate: Candidate, result: ChatResult) -> None:
        ledger = self._ledger()
        if ledger:
            ledger.record(provider=result.provider, model=result.model,
                          prompt_tokens=result.usage.prompt_tokens,
                          completion_tokens=result.usage.completion_tokens,
                          cost_usd=result.cost_usd, latency_s=result.latency_s,
                          ok=True)

    def _record_failure(self, candidate: Candidate, exc: Exception) -> None:
        ledger = self._ledger()
        if ledger:
            ledger.record(provider=candidate.provider.id, model=candidate.model,
                          ok=False, error=f"{type(exc).__name__}: {exc}")
        try:
            from core.selfcheck.monitor import capture_exception
            capture_exception(exc, component=f"provider.{candidate.provider.id}",
                              message="AI provider request failed", severity="medium")
        except Exception:
            pass

    # ── reporting ──────────────────────────────────────────────────────────
    def explain(self, request: ChatRequest) -> list[dict]:
        """A table the Model Manager page or the doctor CLI can render verbatim."""
        candidates, excluded = self.plan(request)
        rows = [{"label": c.label, "selected": index == 0,
                 "estimate_usd": round(c.estimate_usd, 6),
                 "why": self._why(c, request)}
                for index, c in enumerate(candidates)]
        rows.extend({"label": e.label, "selected": False, "estimate_usd": 0.0,
                     "why": f"skipped: {e.reason}"} for e in excluded)
        return rows

    @staticmethod
    def _why(candidate: Candidate, request: ChatRequest) -> str:
        bits = [candidate.provider.kind]
        bits.append("reasoning" if "reasoning" in candidate.spec.capabilities else "chat")
        if candidate.estimate_usd:
            bits.append(f"~${candidate.estimate_usd:.4f}")
        bits.append(f"complexity={request.complexity}")
        return ", ".join(bits)
