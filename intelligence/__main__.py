"""`python -m intelligence <doctor|ask|usage>` — Phase 1's acceptance test.

    doctor   which providers are configured, which answer, which models exist
    ask      one real routed question, prints provider/model/latency/cost
    usage    last 7 days of attempts from data/intelligence_usage.db

The doctor command is what the spec asks for under "connection testing": it
reports "not configured" differently from "unreachable", so a missing key is
never mistaken for an outage (and vice versa).
"""

from __future__ import annotations

import argparse
import sys

from intelligence.config import describe, load_settings
from intelligence.router import ModelRouter
from intelligence.types import ChatRequest, Message, ProviderError, RoutingError
from intelligence.usage import UsageLedger


def _doctor() -> int:
    settings = load_settings()
    for warning in settings.warnings:
        print(f"warning: {warning}")
    print(f"config: {settings.source}")
    print(f"priority: {' > '.join(settings.priority)}\n")

    configured = 0
    reachable = 0
    print(f"{'provider':<12} {'kind':<6} {'status':<34} models")
    print("-" * 96)
    for provider in settings.ordered():
        state = provider.health(refresh=True)
        configured += int(provider.configured)
        reachable += int(state.ok)
        status = describe(provider)
        models = ", ".join(state.models[:4]) if state.models else "-"
        print(f"{provider.id:<12} {provider.kind:<6} {status:<34} {models}")

    print(f"\n{reachable} reachable / {configured} configured / "
          f"{len(settings.providers)} providers known")
    for provider in settings.ordered():
        if provider.configured and not provider.candidate_models():
            hint = {"openai": "OPENAI_MODEL", "anthropic": "ANTHROPIC_MODEL",
                    "openrouter": "OPENROUTER_MODEL",
                    "custom": "CUSTOM_LLM_MODEL"}.get(provider.id)
            if hint:
                print(f"note: {provider.id} is reachable but has no model chosen; "
                      f"set {hint} in .env.")
    if reachable == 0:
        print("No provider can answer yet. Add a key to .env (see .env.example), "
              "or start Ollama / LM Studio locally.")
    return 0 if reachable else 1


def _ask(args: argparse.Namespace) -> int:
    request = ChatRequest(
        messages=(Message("user", args.text),),
        system=args.system or "",
        privacy=args.privacy,
        complexity=args.complexity,
        max_tokens=args.max_tokens,
    )
    router = ModelRouter(ledger=UsageLedger())
    try:
        result = router.complete(request)
    except RoutingError as exc:
        print(f"no answer: {exc}")
        return 1
    except ProviderError as exc:
        print(f"provider error: {exc}")
        return 1
    print(result.text)
    print(f"\n[{result.provider}/{result.model}  "
          f"{result.usage.total_tokens} tokens  {result.latency_s:.2f}s  "
          f"~${result.cost_usd:.6f}]")
    return 0


def _usage(args: argparse.Namespace) -> int:
    ledger = UsageLedger()
    rows = ledger.summary(days=args.days)
    totals = ledger.totals(days=args.days)
    if not rows:
        print(f"no attempts recorded in the last {args.days} day(s).")
        return 0
    print(f"{'provider':<12} {'model':<28} {'calls':>5} {'fail':>5} "
          f"{'tokens':>9} {'cost':>10}")
    print("-" * 76)
    for row in rows:
        tokens = row["prompt_tokens"] + row["completion_tokens"]
        print(f"{row['provider']:<12} {row['model'][:28]:<28} {row['calls']:>5} "
              f"{row['failures']:>5} {tokens:>9} {row['cost_usd']:>10.6f}")
    print("-" * 76)
    print(f"total: {totals.calls} calls, {totals.failures} failed, "
          f"{totals.total_tokens} tokens, ~${totals.cost_usd:.6f}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m intelligence")
    sub = parser.add_subparsers(dest="command")

    sub.add_parser("doctor", help="test every configured provider connection")

    ask = sub.add_parser("ask", help="send one routed question")
    ask.add_argument("text")
    ask.add_argument("--system", default="")
    ask.add_argument("--privacy", choices=["any", "prefer_local", "local_only"],
                     default="any")
    ask.add_argument("--complexity", choices=["low", "medium", "high"],
                     default="medium")
    ask.add_argument("--max-tokens", type=int, default=512)

    usage = sub.add_parser("usage", help="show the local usage ledger")
    usage.add_argument("--days", type=int, default=7)

    args = parser.parse_args(argv)
    command = args.command or "doctor"
    if command == "ask":
        return _ask(args)
    if command == "usage":
        return _usage(args)
    return _doctor()


if __name__ == "__main__":
    sys.exit(main())
