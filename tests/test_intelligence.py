"""Tests for the intelligence layer: adapters, config, router, ledger.

No network, no API keys, no Qt. Every HTTP call goes through a fake transport,
so these tests describe the exact wire format each provider expects — which is
the part that silently breaks when someone edits a body by hand.
"""

from __future__ import annotations

import json
import threading
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from intelligence.config import load_settings
from intelligence.providers import (
    AnthropicProvider,
    GeminiProvider,
    OllamaProvider,
    OpenAICompatibleProvider,
)
from intelligence.router import ModelRouter
from intelligence.config import Settings
from intelligence.types import (
    ChatRequest,
    Message,
    ModelSpec,
    ProviderError,
    RoutingError,
)
from intelligence.usage import UsageLedger, estimate_tokens


class FakeTransport:
    """Records every call and answers from a fixed table."""

    def __init__(self, response: tuple[int, dict]) -> None:
        self.response = response
        self.calls: list[dict] = []

    def __call__(self, method, url, *, headers=None, body=None, timeout=60.0):
        self.calls.append({"method": method, "url": url,
                           "headers": headers or {}, "body": body})
        return self.response


def _spec(name="m1", caps=("chat",), cost_in=0.0, cost_out=0.0, context=0):
    return ModelSpec(name=name, capabilities=frozenset(caps),
                     input_per_mtok=cost_in, output_per_mtok=cost_out,
                     context_tokens=context)


class OpenAIAdapterTests(unittest.TestCase):
    def test_tool_calls_are_parsed_and_schema_types_are_normalized(self):
        http = FakeTransport((200, {
            "choices": [{"message": {"tool_calls": [{
                "id": "call-1", "function": {"name": "open_app",
                                                "arguments": "{\"app_name\":\"Notepad\"}"}
            }]}}],
        }))
        provider = OpenAICompatibleProvider(
            id="openai", label="OpenAI", kind="cloud",
            base_url="https://api.openai.com/v1", api_key="k",
            models=(_spec("gpt-x", ("chat", "tools")),), http=http)
        result = provider.complete(ChatRequest(
            messages=(Message("user", "Open Notepad"),),
            tools=({"name": "open_app", "parameters": {
                "type": "OBJECT", "properties": {"app_name": {"type": "STRING"}}}},)),
            "gpt-x")
        self.assertEqual(result.tool_calls[0]["args"], {"app_name": "Notepad"})
        self.assertEqual(http.calls[0]["body"]["tools"][0]["function"]["parameters"]["type"], "object")

    def test_request_shape_and_usage(self):
        http = FakeTransport((200, {
            "choices": [{"message": {"content": " hello "}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 4},
        }))
        provider = OpenAICompatibleProvider(
            id="openai", label="OpenAI", kind="cloud",
            base_url="https://api.openai.com/v1/", api_key="sk-test",
            models=(_spec("gpt-x", ("chat", "tools")),), http=http)

        result = provider.complete(ChatRequest(
            messages=(Message("user", "hi"),), system="be brief",
            temperature=0.1, max_tokens=64), "gpt-x")

        self.assertEqual(result.text, "hello")
        self.assertEqual(result.usage.prompt_tokens, 10)
        self.assertEqual(result.usage.completion_tokens, 4)

        call = http.calls[0]
        self.assertEqual(call["method"], "POST")
        self.assertEqual(call["url"], "https://api.openai.com/v1/chat/completions")
        self.assertEqual(call["headers"]["Authorization"], "Bearer sk-test")
        self.assertEqual(call["body"]["model"], "gpt-x")
        self.assertEqual(call["body"]["messages"][0],
                         {"role": "system", "content": "be brief"})
        self.assertEqual(call["body"]["messages"][1]["content"], "hi")
        self.assertEqual(call["body"]["max_tokens"], 64)
        self.assertFalse(call["body"]["stream"])

    def test_http_error_is_provider_error_with_message(self):
        http = FakeTransport((401, {"error": {"message": "invalid api key"}}))
        provider = OpenAICompatibleProvider(
            id="openai", label="OpenAI", kind="cloud",
            base_url="https://api.openai.com/v1", api_key="bad",
            models=(_spec(),), http=http)
        with self.assertRaises(ProviderError) as caught:
            provider.complete(ChatRequest(messages=(Message("user", "hi"),)), "m1")
        self.assertIn("invalid api key", str(caught.exception))
        self.assertEqual(caught.exception.status, 401)

    def test_empty_answer_is_an_error_not_a_result(self):
        http = FakeTransport((200, {"choices": [{"message": {"content": "  "}}]}))
        provider = OpenAICompatibleProvider(
            id="openai", label="OpenAI", kind="cloud",
            base_url="https://api.openai.com/v1", api_key="k",
            models=(_spec(),), http=http)
        with self.assertRaises(ProviderError):
            provider.complete(ChatRequest(messages=(Message("user", "hi"),)), "m1")


class AnthropicAdapterTests(unittest.TestCase):
    def test_tool_use_blocks_are_parsed(self):
        http = FakeTransport((200, {
            "content": [{"type": "tool_use", "id": "tool-1", "name": "open_app",
                         "input": {"app_name": "Notepad"}}],
            "usage": {"input_tokens": 4, "output_tokens": 2},
        }))
        provider = AnthropicProvider(
            id="anthropic", label="Claude", kind="cloud",
            base_url="https://api.anthropic.com", api_key="ak",
            models=(_spec("claude-x", ("chat", "tools")),), http=http)
        result = provider.complete(ChatRequest(
            messages=(Message("user", "Open Notepad"),),
            tools=({"name": "open_app", "parameters": {
                "type": "OBJECT", "properties": {}}},)), "claude-x")
        self.assertEqual(result.tool_calls[0]["name"], "open_app")
        self.assertEqual(http.calls[0]["body"]["tools"][0]["input_schema"]["type"], "object")

    def test_system_is_top_level_and_usage_parsed(self):
        http = FakeTransport((200, {
            "content": [{"type": "text", "text": "ok"}, {"type": "text", "text": "!"}],
            "usage": {"input_tokens": 7, "output_tokens": 2},
        }))
        provider = AnthropicProvider(
            id="anthropic", label="Claude", kind="cloud",
            base_url="https://api.anthropic.com", api_key="ak",
            models=(_spec("claude-x"),), http=http)

        result = provider.complete(ChatRequest(
            messages=(Message("user", "question"),), system="sys",
            max_tokens=32), "claude-x")

        self.assertEqual(result.text, "ok!")
        self.assertEqual(result.usage.prompt_tokens, 7)

        call = http.calls[0]
        self.assertEqual(call["url"], "https://api.anthropic.com/v1/messages")
        self.assertEqual(call["headers"]["x-api-key"], "ak")
        self.assertEqual(call["headers"]["anthropic-version"], "2023-06-01")
        self.assertEqual(call["body"]["system"], "sys")
        # No "system" role inside messages: Anthropic rejects it.
        self.assertEqual(call["body"]["messages"],
                         [{"role": "user", "content": "question"}])


class GeminiAdapterTests(unittest.TestCase):
    def test_key_in_query_and_role_mapping(self):
        http = FakeTransport((200, {
            "candidates": [{"content": {"parts": [{"text": "a"}, {"text": "b"}]}}],
            "usageMetadata": {"promptTokenCount": 5, "candidatesTokenCount": 3},
        }))
        provider = GeminiProvider(
            id="gemini", label="Gemini", kind="cloud",
            base_url="https://generativelanguage.googleapis.com", api_key="gk",
            models=(_spec("gemini-x", ("chat", "vision")),), http=http)

        result = provider.complete(ChatRequest(
            messages=(Message("user", "q1"), Message("assistant", "a1"),
                      Message("user", "q2")),
            system="sys", max_tokens=16), "gemini-x")

        self.assertEqual(result.text, "ab")
        self.assertEqual(result.usage.total_tokens, 8)

        call = http.calls[0]
        self.assertIn("/v1beta/models/gemini-x:generateContent", call["url"])
        self.assertIn("key=gk", call["url"])
        self.assertEqual([c["role"] for c in call["body"]["contents"]],
                         ["user", "model", "user"])
        self.assertEqual(call["body"]["systemInstruction"]["parts"][0]["text"], "sys")

    def test_native_stream_emits_chunks_and_usage(self):
        chunks = [
            SimpleNamespace(
                text="hello ",
                usage_metadata=SimpleNamespace(
                    prompt_token_count=4, candidates_token_count=1)),
            SimpleNamespace(
                text="world",
                usage_metadata=SimpleNamespace(
                    prompt_token_count=4, candidates_token_count=2)),
        ]
        models = SimpleNamespace(
            generate_content_stream=lambda **_kwargs: iter(chunks))
        client = SimpleNamespace(models=models)
        provider = GeminiProvider(
            id="gemini", label="Gemini", kind="cloud",
            base_url="https://generativelanguage.googleapis.com", api_key="gk",
            models=(_spec("gemini-x"),))
        tokens = []
        with patch("google.genai.Client", return_value=client) as make_client:
            result = provider.stream(
                ChatRequest(messages=(Message("user", "question"),)),
                "gemini-x", tokens.append, threading.Event())
        self.assertEqual(make_client.call_args.kwargs["http_options"]["api_version"],
                         "v1beta")
        self.assertEqual(tokens, ["hello ", "world"])
        self.assertEqual(result.text, "hello world")
        self.assertEqual(result.usage.total_tokens, 6)


class OllamaAdapterTests(unittest.TestCase):
    def test_discovery_starts_installed_local_ollama_after_connection_refusal(self):
        def unavailable(*_args, **_kwargs):
            raise ProviderError("http", "ConnectionRefusedError")

        provider = OllamaProvider(
            id="ollama", label="Ollama", kind="local",
            base_url="http://127.0.0.1:11434", http=unavailable)
        with patch("core.local_fallback.ensure_ollama",
                   return_value=("lfm3-vl:latest",)):
            self.assertEqual(provider._discover(), ["lfm3-vl:latest"])

    def test_local_chat_has_no_auth_header(self):
        http = FakeTransport((200, {"message": {"content": "local"},
                                    "prompt_eval_count": 12, "eval_count": 3}))
        provider = OllamaProvider(
            id="ollama", label="Ollama", kind="local",
            base_url="http://127.0.0.1:11434", api_key="",
            models=(_spec("llama", ("chat", "tools")),), http=http)

        result = provider.complete(ChatRequest(messages=(Message("user", "hi"),),
                                               max_tokens=50), "llama")

        self.assertEqual(result.text, "local")
        self.assertEqual(result.usage.prompt_tokens, 12)
        call = http.calls[0]
        self.assertEqual(call["url"], "http://127.0.0.1:11434/api/chat")
        self.assertNotIn("Authorization", call["headers"])
        self.assertFalse(call["body"]["stream"])

    def test_health_reports_unreachable_without_raising(self):
        def boom(*args, **kwargs):
            raise AssertionError("transport must not receive a call")
        provider = OllamaProvider(id="ollama", label="Ollama", kind="local",
                                  base_url="http://127.0.0.1:11434",
                                  models=(_spec("llama"),), http=boom)
        # Configured models mean health is not called during routing at all.
        self.assertEqual(provider.candidate_models(), ("llama",))


class ConfigTests(unittest.TestCase):
    def test_env_decides_what_is_configured(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = load_settings(
                path=Path(tmp) / "missing.json",
                env={"GEMINI_API_KEY": "gk",
                     "GEMINI_MODEL": "gemini-test-flash",
                     "OLLAMA_BASE_URL": "http://127.0.0.1:11434",
                     "OLLAMA_MODEL": "llama3.1"},
            )
        by_id = settings.by_id()
        self.assertTrue(by_id["gemini"].configured)
        self.assertTrue(by_id["ollama"].configured)
        self.assertFalse(by_id["openai"].configured)
        self.assertNotIn("custom", by_id, "no URL means no custom provider")
        self.assertEqual(by_id["gemini"].candidate_models(), ("gemini-test-flash",))
        self.assertEqual(by_id["ollama"].candidate_models(), ("llama3.1",))
        self.assertEqual(by_id["ollama"].kind, "local")
        # A named cloud model keeps its product line's capabilities.
        self.assertIn("vision",
                      by_id["gemini"].spec_for("gemini-test-flash").capabilities)

    def test_json_overrides_prices_capabilities_and_priority(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "intelligence.json"
            path.write_text(json.dumps({
                "priority": ["ollama", "gemini"],
                "providers": {
                    "gemini": {"models": {
                        "gemini-3.8-flash": {"capabilities": ["chat", "vision"],
                                             "input_per_mtok": 0.3,
                                             "output_per_mtok": 2.5,
                                             "context_tokens": 100000}}},
                },
            }), encoding="utf-8")
            settings = load_settings(path=path, env={"GEMINI_API_KEY": "gk"})
        self.assertEqual(settings.priority, ("ollama", "gemini"))
        gemini = settings.by_id()["gemini"]
        spec = gemini.spec_for("gemini-3.8-flash")
        self.assertIn("vision", spec.capabilities)
        self.assertAlmostEqual(spec.estimate_cost(1_000_000, 0), 0.3)

    def test_malformed_json_does_not_crash(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.json"
            path.write_text("{not json", encoding="utf-8")
            settings = load_settings(path=path, env={"GEMINI_API_KEY": "gk"})
        self.assertTrue(settings.warnings)
        self.assertIn("gemini", settings.by_id())


class StubProvider(OpenAICompatibleProvider):
    """A provider whose transport is a Python function, not HTTP."""

    def __init__(self, *, provider_id, kind="cloud", models, answer="ok",
                 fail=False, fail_detail="simulated outage", api_key="k"):
        super().__init__(id=provider_id, label=provider_id, kind=kind,
                         base_url="http://stub", api_key=api_key,
                         models=tuple(models), http=FakeTransport((200, {})))
        self.answer = answer
        self.fail = fail
        self.fail_detail = fail_detail
        self.calls = 0

    def _complete(self, request, model):
        self.calls += 1
        if self.fail:
            raise ProviderError(self.id, self.fail_detail)
        from intelligence.types import Usage
        return self.answer, Usage(10, 5)


def _request(**kwargs) -> ChatRequest:
    kwargs.setdefault("messages", (Message("user", "hello"),))
    return ChatRequest(**kwargs)


def _settings(providers, priority) -> Settings:
    return Settings(providers=tuple(providers), priority=tuple(priority))


class RouterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ledger = UsageLedger(Path(self.tmp.name) / "usage.db")
        # Provider failures here are deliberate fake responses. Do not persist
        # them as live machine incidents while exercising failover behaviour.
        monitor = patch("core.selfcheck.monitor.capture_exception")
        monitor.start()
        self.addCleanup(monitor.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def test_local_only_never_leaves_the_machine(self):
        cloud = StubProvider(provider_id="gemini", models=[_spec("g")])
        local = StubProvider(provider_id="ollama", kind="local",
                             models=[_spec("llama")])
        router = ModelRouter(_settings([cloud, local], ["gemini", "ollama"]),
                             ledger=self.ledger)
        result = router.complete(_request(privacy="local_only"))
        self.assertEqual(result.provider, "ollama")
        self.assertEqual(cloud.calls, 0)

    def test_prefer_local_ranks_local_first_even_below_in_priority(self):
        cloud = StubProvider(provider_id="gemini", models=[_spec("g")])
        local = StubProvider(provider_id="ollama", kind="local",
                             models=[_spec("llama")])
        router = ModelRouter(_settings([cloud, local], ["gemini", "ollama"]),
                             ledger=self.ledger)
        result = router.complete(_request(privacy="prefer_local"))
        self.assertEqual(result.provider, "ollama")

    def test_capabilities_are_a_hard_filter(self):
        text_only = StubProvider(provider_id="gemini", models=[_spec("g")])
        vision = StubProvider(provider_id="openai",
                              models=[_spec("v", ("chat", "vision"))])
        router = ModelRouter(_settings([text_only, vision], ["gemini", "openai"]),
                             ledger=self.ledger)
        result = router.complete(_request(needs=frozenset({"chat", "vision"})))
        self.assertEqual(result.provider, "openai")
        self.assertEqual(text_only.calls, 0)

    def test_low_complexity_prefers_the_free_model(self):
        cloud = StubProvider(provider_id="gemini",
                             models=[_spec("g", cost_in=1.0, cost_out=1.0)])
        local = StubProvider(provider_id="ollama", kind="local",
                             models=[_spec("llama")])
        router = ModelRouter(_settings([cloud, local], ["gemini", "ollama"]),
                             ledger=self.ledger)
        self.assertEqual(router.complete(_request(complexity="low")).provider,
                         "ollama")

    def test_max_cost_rejects_expensive_candidates(self):
        expensive = StubProvider(provider_id="openai",
                                 models=[_spec("v", cost_in=100.0, cost_out=100.0)])
        router = ModelRouter(_settings([expensive], ["openai"]), ledger=self.ledger)
        with self.assertRaises(RoutingError):
            router.complete(_request(max_cost_usd=0.0001))

    def test_fallback_records_the_failure_then_the_success(self):
        broken = StubProvider(provider_id="gemini", models=[_spec("g")], fail=True)
        working = StubProvider(provider_id="openai", models=[_spec("o")])
        router = ModelRouter(_settings([broken, working], ["gemini", "openai"]),
                             ledger=self.ledger)
        result = router.complete(_request())
        self.assertEqual(result.provider, "openai")
        rows = self.ledger.recent()
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["ok"], 1)          # newest first
        self.assertEqual(rows[1]["ok"], 0)
        self.assertIn("simulated outage", rows[1]["error"])

    def test_stream_falls_back_and_reports_the_selected_provider(self):
        broken = StubProvider(provider_id="gemini", models=[_spec("g")], fail=True)
        working = StubProvider(provider_id="ollama", kind="local",
                               models=[_spec("local")], answer="local answer")
        router = ModelRouter(_settings([broken, working], ["gemini", "ollama"]),
                             ledger=self.ledger)
        tokens, providers = [], []
        result = router.stream(
            _request(), tokens.append,
            on_provider=lambda provider, model: providers.append((provider, model)))
        self.assertEqual(result.provider, "ollama")
        self.assertEqual(tokens, ["local answer"])
        self.assertEqual(providers, [("gemini", "g"), ("ollama", "local")])

    def test_stream_skips_other_models_after_server_side_provider_failure(self):
        broken = StubProvider(
            provider_id="ollama", kind="local",
            models=[_spec("local-a"), _spec("local-b")], fail=True,
            fail_detail="HTTP 500: wsarecv connection closed while running model",
        )
        working = StubProvider(provider_id="openai", models=[_spec("cloud")],
                               answer="fallback answer")
        router = ModelRouter(
            _settings([broken, working], ["ollama", "openai"]),
            ledger=self.ledger,
        )
        result = router.stream(_request(), lambda _token: None)
        self.assertEqual(result.provider, "openai")
        self.assertEqual(broken.calls, 1)
        self.assertEqual(working.calls, 1)

    def test_all_failing_raises_with_every_reason(self):
        a = StubProvider(provider_id="gemini", models=[_spec("g")], fail=True)
        b = StubProvider(provider_id="openai", models=[_spec("o")], fail=True)
        router = ModelRouter(_settings([a, b], ["gemini", "openai"]),
                             ledger=self.ledger)
        with self.assertRaises(RoutingError) as caught:
            router.complete(_request())
        self.assertIn("gemini", str(caught.exception))
        self.assertIn("openai", str(caught.exception))
        self.assertEqual(len(caught.exception.attempts), 2)

    def test_unconfigured_provider_is_explained_not_tried(self):
        cloud = StubProvider(provider_id="openai", api_key="",
                             models=[_spec("o")])
        router = ModelRouter(_settings([cloud], ["openai"]), ledger=self.ledger)
        with self.assertRaises(RoutingError) as caught:
            router.complete(_request())
        self.assertIn("not configured", str(caught.exception))
        self.assertEqual(cloud.calls, 0)

    def test_explain_lists_selection_and_rejections(self):
        cloud = StubProvider(provider_id="gemini", models=[_spec("g")])
        local = StubProvider(provider_id="ollama", kind="local",
                             models=[_spec("llama")])
        router = ModelRouter(_settings([cloud, local], ["gemini", "ollama"]),
                             ledger=self.ledger)
        rows = router.explain(_request(privacy="local_only"))
        selected = [r for r in rows if r["selected"]]
        self.assertEqual([r["label"] for r in selected], ["ollama/llama"])
        rejected = [r for r in rows if not r["selected"]]
        self.assertTrue(any("local_only" in r["why"] for r in rejected))


class LedgerTests(unittest.TestCase):
    def test_totals_and_clear(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = UsageLedger(Path(tmp) / "nested" / "usage.db")
            ledger.record(provider="gemini", model="g", prompt_tokens=10,
                          completion_tokens=5, cost_usd=0.01)
            ledger.record(provider="gemini", model="g", ok=False, error="boom")
            totals = ledger.totals(days=7)
            self.assertEqual(totals.calls, 2)
            self.assertEqual(totals.failures, 1)
            self.assertEqual(totals.total_tokens, 15)
            self.assertAlmostEqual(totals.cost_usd, 0.01)
            self.assertEqual(len(ledger.summary(days=7)), 1)
            ledger.clear()
            self.assertEqual(ledger.totals(days=7).calls, 0)

    def test_estimate_tokens_is_a_lower_bound_for_short_text(self):
        self.assertEqual(estimate_tokens(""), 0)
        self.assertEqual(estimate_tokens("abcd"), 1)
        self.assertEqual(estimate_tokens("a" * 401), 101)


if __name__ == "__main__":
    unittest.main()
