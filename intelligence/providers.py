"""Adapters that turn one ChatRequest into four different HTTP dialects.

WHY NOT A LIBRARY

    The official SDKs would add three dependencies, three release cadences and
    three ways to print warnings to stderr. What JARVIS needs is one POST per
    call, a text answer and token counts. `urllib` does that on every Python
    install, works behind the user's proxy settings, and never surprises the
    console — which this app cares about.

TRANSPORT IS INJECTABLE

    Every adapter accepts `http=`, a function with the same shape as
    `http_json`. Tests pass a fake and assert on the exact URL, headers and body
    without a network, an API key or a mock library. In production the default
    is used and nothing else changes.

FAILURE CONTRACT

    Adapters raise ProviderError for anything that is not a usable answer
    (network error, non-2xx, empty content). They never return a fabricated
    string. The router catches ProviderError and moves to the next candidate.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
import threading
from typing import Any, Callable, Iterable, Optional

from intelligence.types import (
    ChatRequest,
    ChatResult,
    Health,
    ModelSpec,
    ProviderError,
    Usage,
)

Transport = Callable[..., tuple[int, dict]]


def http_json(method: str, url: str, *, headers: Optional[dict] = None,
              body: Optional[dict] = None, timeout: float = 60.0) -> tuple[int, dict]:
    """One JSON round-trip. Returns (status, payload); never raises for HTTP status.

    A non-2xx answer is returned with its parsed body so the caller can quote the
    provider's own error message ("invalid x-api-key") instead of a bare 401.
    Only transport-level failures (DNS, refused, timeout) raise, and they raise
    ProviderError so the router can fall through.
    """
    data = json.dumps(body).encode("utf-8") if body is not None else None
    request = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
            status = int(getattr(response, "status", 200) or 200)
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        status = int(exc.code)
    except Exception as exc:                       # DNS, refused, TLS, timeout
        raise ProviderError("http", f"{type(exc).__name__}: {exc}") from exc

    try:
        payload = json.loads(raw.decode("utf-8")) if raw else {}
    except Exception:
        payload = {"raw": raw.decode("utf-8", "replace")[:500]}
    return status, payload if isinstance(payload, dict) else {"data": payload}


def _error_text(payload: dict) -> str:
    """The most specific human sentence available in an error payload."""
    error = payload.get("error")
    if isinstance(error, dict):
        for key in ("message", "detail", "type"):
            if error.get(key):
                return str(error[key])[:300]
    if isinstance(error, str) and error:
        return error[:300]
    for key in ("message", "detail", "raw"):
        if payload.get(key):
            return str(payload[key])[:300]
    return "no detail in response"


def _schema_lowercase(value):
    if isinstance(value, dict):
        return {key: (str(item).lower() if key == "type" and isinstance(item, str)
                      else _schema_lowercase(item))
                for key, item in value.items()}
    if isinstance(value, list):
        return [_schema_lowercase(item) for item in value]
    return value


def _openai_tools(tools: Iterable[dict]) -> list[dict]:
    return [{"type": "function", "function": {
        "name": str(tool.get("name") or ""),
        "description": str(tool.get("description") or ""),
        "parameters": _schema_lowercase(
            tool.get("parameters") or {"type": "OBJECT", "properties": {}}),
    }} for tool in tools if isinstance(tool, dict) and tool.get("name")]


def _decode_tool_args(raw) -> dict:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw or "{}")
        except json.JSONDecodeError as exc:
            raise ProviderError("tools", f"invalid tool arguments: {exc.msg}") from None
        if isinstance(parsed, dict):
            return parsed
    raise ProviderError("tools", "tool arguments must be a JSON object")


class Provider:
    """Base adapter. Subclasses implement `_complete` and `_discover`.

    `configured` is about credentials, `health()` is about reachability; the
    router checks the first for free and the second only when it needs the
    model list or a doctor report.
    """

    def __init__(self, *, id: str, label: str, kind: str, base_url: str,
                 api_key: str = "", models: Iterable[ModelSpec] = (),
                 timeout: float = 60.0, http: Transport = http_json,
                 auto_select: bool = False,
                 default_capabilities: frozenset[str] = frozenset({"chat"})) -> None:
        self.id = id
        self.label = label
        self.kind = kind                       # "local" | "cloud"
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.models = tuple(models)
        self.timeout = timeout
        # True only where "the first model the server lists" is a reasonable
        # answer: the user's own local installs, and Gemini (where a flash
        # model is the sane default). A cloud catalogue of hundreds is not.
        self.auto_select = auto_select
        # Capabilities assumed for models that have no explicit ModelSpec. Set
        # per product line (Gemini/OpenAI/Claude are multimodal + tool-capable);
        # left as text-only everywhere the family is unknown.
        self.default_capabilities = frozenset(default_capabilities)
        # Set by intelligence.config from the provider's *_MODEL variable. A
        # hint is used when no price/capability list was configured for it.
        self.default_model_hint = ""
        self._http = http
        self._health: Optional[Health] = None
        self._health_at = 0.0

    # ── what the router asks ───────────────────────────────────────────────
    @property
    def configured(self) -> bool:
        """True when this provider could work. Local servers need only an URL."""
        return bool(self.base_url) and (bool(self.api_key) or self.kind == "local")

    def model_specs(self) -> tuple[ModelSpec, ...]:
        return self.models

    def candidate_models(self) -> tuple[str, ...]:
        """Configured models, else the chosen default, else the first discovered.

        Returning every model a server lists would let the router pick a random
        entry from OpenRouter's hundreds. One explicit default is reviewable;
        a catalogue is not.
        """
        if self.models:
            return tuple(spec.name for spec in self.models)
        if self.default_model_hint:
            return (self.default_model_hint,)
        if self.auto_select:
            return self._pick_discovered(self.health().models)
        return ()

    @staticmethod
    def _pick_discovered(models: Iterable[str]) -> tuple[str, ...]:
        """One reviewable default, not the whole catalogue.

        "flash" wins on Gemini because it is the fast text model; talking
        variants (tts/audio) and image/embedding models are never chat answers.
        """
        names = [str(m) for m in models if m]
        noisy = ("tts", "audio", "image", "embedding", "aqa", "learnlm")

        def clean(name: str) -> bool:
            return not any(marker in name.lower() for marker in noisy)

        for name in names:
            if clean(name) and "flash" in name.lower():
                return (name,)
        for name in names:
            if clean(name):
                return (name,)
        return (names[0],) if names else ()

    def spec_for(self, model: str) -> ModelSpec:
        for spec in self.models:
            if spec.name == model:
                return spec
        # A discovered model has no price list attached. Zero cost is honest:
        # the ledger then shows tokens without a made-up bill.
        return ModelSpec(name=model, capabilities=self.default_capabilities)

    def health(self, *, refresh: bool = False, ttl: float = 60.0) -> Health:
        if not refresh and self._health is not None and time.time() - self._health_at < ttl:
            return self._health
        if not self.configured:
            result = Health(False, "not configured (missing key or URL)")
        else:
            try:
                models = tuple(self._discover())
                result = Health(True, "reachable", models)
            except ProviderError as exc:
                result = Health(False, exc.detail)
            except Exception as exc:           # a bug in an adapter must not crash
                result = Health(False, f"{type(exc).__name__}: {exc}")
        self._health = result
        self._health_at = time.time()
        return result

    # ── what the router calls ──────────────────────────────────────────────
    def complete(self, request: ChatRequest, model: str) -> ChatResult:
        if not self.configured:
            raise ProviderError(self.id, "not configured")
        started = time.perf_counter()
        response = self._complete(request, model)
        text, usage = response[:2]
        tool_calls = response[2] if len(response) > 2 else ()
        if not (text or "").strip() and not tool_calls:
            raise ProviderError(self.id, f"{model} returned an empty answer")
        spec = self.spec_for(model)
        cost = spec.estimate_cost(usage.prompt_tokens, usage.completion_tokens)
        return ChatResult(text=(text or "").strip(), provider=self.id, model=model,
                          usage=usage, cost_usd=cost,
                          latency_s=time.perf_counter() - started,
                          tool_calls=tuple(tool_calls or ()))

    def stream(self, request: ChatRequest, model: str,
               on_token: Callable[[str], None],
               stop_event: threading.Event | None = None) -> ChatResult:
        """Default streaming adapter for providers without native streaming."""
        result = self.complete(request, model)
        if not (stop_event and stop_event.is_set()):
            on_token(result.text)
        return result

    # ── subclasses implement these ─────────────────────────────────────────
    def _complete(self, request: ChatRequest, model: str) -> tuple[str, Usage]:
        raise NotImplementedError

    def _discover(self) -> list[str]:
        """Model ids the server lists. Empty list = reachable but no list."""
        return []

    # ── shared helpers ─────────────────────────────────────────────────────
    def _get(self, url: str, headers: Optional[dict] = None) -> tuple[int, dict]:
        return self._http("GET", url, headers=headers or {}, body=None,
                          timeout=min(self.timeout, 15.0))

    def _post(self, url: str, headers: dict, body: dict) -> tuple[int, dict]:
        return self._http("POST", url, headers=headers, body=body, timeout=self.timeout)

    def _require_ok(self, status: int, payload: dict) -> None:
        if status < 200 or status >= 300:
            raise ProviderError(self.id, f"HTTP {status}: {_error_text(payload)}", status)

    @staticmethod
    def _messages(request: ChatRequest, *, system_role: bool = True) -> list[dict]:
        out: list[dict] = []
        if request.system and system_role:
            out.append({"role": "system", "content": request.system})
        out.extend({"role": m.role, "content": m.content} for m in request.messages)
        return out


class OpenAICompatibleProvider(Provider):
    """OpenAI, OpenRouter, LM Studio, LocalAI, vLLM — one dialect.

    The only differences are the base URL, whether a key is required, and two
    optional OpenRouter attribution headers (which OpenRouter uses for its
    public rankings; omitting them is allowed).
    """

    def __init__(self, *, extra_headers: Optional[dict] = None, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.extra_headers = dict(extra_headers or {})

    def _headers(self) -> dict:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        headers.update(self.extra_headers)
        return headers

    def _discover(self) -> list[str]:
        status, payload = self._get(f"{self.base_url}/models", self._headers())
        self._require_ok(status, payload)
        return [str(item.get("id")) for item in payload.get("data", [])
                if isinstance(item, dict) and item.get("id")]

    def _complete(self, request: ChatRequest, model: str) -> tuple[str, Usage]:
        body: dict[str, Any] = {
            "model": model,
            "messages": self._messages(request),
            "temperature": request.temperature,
            "max_tokens": request.max_tokens,
            "stream": False,
        }
        if request.tools:
            body["tools"] = _openai_tools(request.tools)
        status, payload = self._post(f"{self.base_url}/chat/completions",
                                     self._headers(), body)
        self._require_ok(status, payload)
        choices = payload.get("choices") or []
        if not choices:
            raise ProviderError(self.id, "response contains no choices")
        message = choices[0].get("message") or {}
        text = message.get("content") or ""
        if isinstance(text, list):             # some servers return content parts
            text = "".join(str(part.get("text", "")) for part in text
                           if isinstance(part, dict))
        use = payload.get("usage") or {}
        calls = []
        for item in message.get("tool_calls") or []:
            function = item.get("function") or {}
            name = str(function.get("name") or "")
            if name:
                calls.append({"id": str(item.get("id") or ""), "name": name,
                              "args": _decode_tool_args(function.get("arguments"))})
        return str(text), Usage(int(use.get("prompt_tokens") or 0),
                                int(use.get("completion_tokens") or 0)), calls


class OllamaProvider(Provider):
    """Ollama's native /api/chat. No key, no cloud, no cost."""

    def _discover(self) -> list[str]:
        try:
            status, payload = self._get(f"{self.base_url}/api/tags")
        except ProviderError:
            # The assistant is expected to work offline. If the installed
            # default Ollama service is stopped, start it once and discover
            # models again; custom endpoints remain user-managed.
            from core.local_fallback import ensure_ollama
            models = ensure_ollama(self.base_url)
            if models:
                return list(models)
            raise
        self._require_ok(status, payload)
        return [str(item.get("name")) for item in payload.get("models", [])
                if isinstance(item, dict) and item.get("name")]

    def _complete(self, request: ChatRequest, model: str) -> tuple[str, Usage]:
        body = {
            "model": model,
            "messages": self._messages(request),
            "stream": False,
            "think": False,
            "options": {"temperature": request.temperature,
                        "num_predict": request.max_tokens},
        }
        if request.tools:
            body["tools"] = _openai_tools(request.tools)
        status, payload = self._post(f"{self.base_url}/api/chat",
                                     {"Content-Type": "application/json"}, body)
        self._require_ok(status, payload)
        message = payload.get("message") or {}
        calls = []
        for item in message.get("tool_calls") or []:
            function = item.get("function") or {}
            name = str(function.get("name") or "")
            if name:
                calls.append({"id": str(item.get("id") or ""), "name": name,
                              "args": _decode_tool_args(function.get("arguments"))})
        return (str(message.get("content") or ""),
                Usage(int(payload.get("prompt_eval_count") or 0),
                      int(payload.get("eval_count") or 0)), calls)

    def stream(self, request: ChatRequest, model: str,
               on_token: Callable[[str], None],
               stop_event: threading.Event | None = None) -> ChatResult:
        if request.tools:
            return super().stream(request, model, on_token, stop_event)
        from intelligence.ollama import stream_chat

        result = stream_chat(
            self.base_url, model,
            ({"role": message.role, "content": message.content}
             for message in request.messages),
            on_token, stop_event=stop_event, system=request.system,
            temperature=request.temperature, max_tokens=request.max_tokens,
            timeout=self.timeout,
        )
        if not result.get("ok"):
            raise ProviderError(self.id, str(result.get("error") or "stream failed"))
        text = str(result.get("reply") or "").strip()
        if not text and not (stop_event and stop_event.is_set()):
            raise ProviderError(self.id, f"{model} returned an empty answer")
        usage = Usage(int(result.get("prompt_tokens") or 0),
                      int(result.get("completion_tokens") or 0))
        spec = self.spec_for(model)
        return ChatResult(text=text, provider=self.id, model=model, usage=usage,
                          latency_s=float(result.get("latency_s") or 0),
                          cost_usd=spec.estimate_cost(
                              usage.prompt_tokens, usage.completion_tokens))

    def catalogue(self) -> dict:
        """Full native model metadata for Settings. Never downloads or deletes."""
        from intelligence.ollama import tags
        return tags(self.base_url)


class AnthropicProvider(Provider):
    """Anthropic's Messages API. System prompt is a top-level field, not a turn."""

    API_VERSION = "2023-06-01"

    def _headers(self) -> dict:
        return {"Content-Type": "application/json", "x-api-key": self.api_key,
                "anthropic-version": self.API_VERSION}

    def _discover(self) -> list[str]:
        status, payload = self._get(f"{self.base_url}/v1/models", self._headers())
        self._require_ok(status, payload)
        return [str(item.get("id")) for item in payload.get("data", [])
                if isinstance(item, dict) and item.get("id")]

    def _complete(self, request: ChatRequest, model: str) -> tuple[str, Usage]:
        body: dict[str, Any] = {
            "model": model,
            "max_tokens": request.max_tokens,
            "temperature": request.temperature,
            "messages": self._messages(request, system_role=False),
        }
        if request.system:
            body["system"] = request.system
        if request.tools:
            body["tools"] = [{
                "name": str(tool.get("name") or ""),
                "description": str(tool.get("description") or ""),
                "input_schema": _schema_lowercase(
                    tool.get("parameters") or {"type": "object", "properties": {}}),
            } for tool in request.tools if tool.get("name")]
        status, payload = self._post(f"{self.base_url}/v1/messages", self._headers(), body)
        self._require_ok(status, payload)
        parts = [block.get("text", "") for block in payload.get("content", [])
                 if isinstance(block, dict) and block.get("type") == "text"]
        calls = [{"id": str(block.get("id") or ""), "name": str(block.get("name") or ""),
                  "args": block.get("input") if isinstance(block.get("input"), dict) else {}}
                 for block in payload.get("content", [])
                 if isinstance(block, dict) and block.get("type") == "tool_use"
                 and block.get("name")]
        use = payload.get("usage") or {}
        return "".join(parts), Usage(int(use.get("input_tokens") or 0),
                                     int(use.get("output_tokens") or 0)), calls


class GeminiProvider(Provider):
    """Google Generative Language REST. The key travels in the query string."""

    def _url(self, path: str) -> str:
        joiner = "&" if "?" in path else "?"
        return f"{self.base_url}{path}{joiner}key={self.api_key}"

    def _discover(self) -> list[str]:
        status, payload = self._get(self._url("/v1beta/models"))
        self._require_ok(status, payload)
        out = []
        for item in payload.get("models", []):
            if not isinstance(item, dict):
                continue
            methods = item.get("supportedGenerationMethods") or []
            if methods and "generateContent" not in methods:
                continue
            name = str(item.get("name", ""))
            if name:
                out.append(name.split("/", 1)[-1])
        return out

    def _complete(self, request: ChatRequest, model: str) -> tuple[str, Usage]:
        contents = [{"role": "model" if m.role == "assistant" else "user",
                     "parts": [{"text": m.content}]} for m in request.messages]
        body: dict[str, Any] = {
            "contents": contents,
            "generationConfig": {"temperature": request.temperature,
                                 "maxOutputTokens": request.max_tokens},
        }
        if request.system:
            body["systemInstruction"] = {"parts": [{"text": request.system}]}
        status, payload = self._post(self._url(f"/v1beta/models/{model}:generateContent"),
                                     {"Content-Type": "application/json"}, body)
        self._require_ok(status, payload)
        candidates = payload.get("candidates") or []
        if not candidates:
            raise ProviderError(self.id, "response contains no candidates")
        parts = ((candidates[0].get("content") or {}).get("parts")) or []
        text = "".join(str(part.get("text", "")) for part in parts
                       if isinstance(part, dict))
        meta = payload.get("usageMetadata") or {}
        return text, Usage(int(meta.get("promptTokenCount") or 0),
                           int(meta.get("candidatesTokenCount") or 0))

    def stream(self, request: ChatRequest, model: str,
               on_token: Callable[[str], None],
               stop_event: threading.Event | None = None) -> ChatResult:
        if not self.configured:
            raise ProviderError(self.id, "not configured")
        try:
            from google import genai
            from google.genai import types
        except Exception as exc:
            raise ProviderError(self.id, f"google-genai unavailable: {exc}") from exc

        contents = [
            types.Content(
                role="model" if message.role == "assistant" else "user",
                parts=[types.Part(text=message.content)],
            )
            for message in request.messages
        ]
        config = types.GenerateContentConfig(
            system_instruction=request.system or None,
            temperature=request.temperature,
            max_output_tokens=request.max_tokens,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(
                disable=True),
            tools=([types.Tool(function_declarations=[
                types.FunctionDeclaration(
                    name=str(tool.get("name") or ""),
                    description=str(tool.get("description") or ""),
                    parameters=tool.get("parameters") or {"type": "OBJECT", "properties": {}},
                ) for tool in request.tools if tool.get("name")
            ])] if request.tools else None),
        )
        started = time.perf_counter()
        chunks: list[str] = []
        tool_calls: list[dict] = []
        usage = Usage()
        try:
            # `system_instruction` is sent on this request. Gemini serves that
            # field on v1beta; the SDK otherwise defaults to v1 and returns
            # INVALID_ARGUMENT before any stream tokens arrive.
            http_options = {
                "timeout": int(max(1.0, self.timeout) * 1000),
                "api_version": "v1beta",
            }
            if self.base_url != "https://generativelanguage.googleapis.com":
                http_options["base_url"] = self.base_url
            client = genai.Client(api_key=self.api_key, http_options=http_options)
            stream = client.models.generate_content_stream(
                model=model, contents=contents, config=config)
            for chunk in stream:
                if stop_event and stop_event.is_set():
                    close = getattr(stream, "close", None)
                    if close:
                        close()
                    break
                text = str(getattr(chunk, "text", "") or "")
                if text:
                    chunks.append(text)
                    on_token(text)
                for candidate in getattr(chunk, "candidates", None) or []:
                    content = getattr(candidate, "content", None)
                    for part in getattr(content, "parts", None) or []:
                        call = getattr(part, "function_call", None)
                        name = str(getattr(call, "name", "") or "")
                        if name:
                            args = getattr(call, "args", {}) or {}
                            tool_calls.append({"id": "", "name": name,
                                               "args": dict(args) if isinstance(args, dict) else {}})
                metadata = getattr(chunk, "usage_metadata", None)
                if metadata is not None:
                    usage = Usage(
                        int(getattr(metadata, "prompt_token_count", 0) or 0),
                        int(getattr(metadata, "candidates_token_count", 0) or 0),
                    )
        except Exception as exc:
            raise ProviderError(self.id, f"stream failed: {exc}") from exc

        text = "".join(chunks).strip()
        if not text and not tool_calls and not (stop_event and stop_event.is_set()):
            raise ProviderError(self.id, f"{model} returned an empty answer")
        spec = self.spec_for(model)
        return ChatResult(text=text, provider=self.id, model=model, usage=usage,
                          latency_s=time.perf_counter() - started,
                          cost_usd=spec.estimate_cost(
                              usage.prompt_tokens, usage.completion_tokens),
                          tool_calls=tuple(tool_calls))


PROVIDER_CLASSES = {
    "openai": OpenAICompatibleProvider,
    "nvidia": OpenAICompatibleProvider,
    "openrouter": OpenAICompatibleProvider,
    "lmstudio": OpenAICompatibleProvider,
    "custom": OpenAICompatibleProvider,
    "ollama": OllamaProvider,
    "anthropic": AnthropicProvider,
    "gemini": GeminiProvider,
}
