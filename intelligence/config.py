"""Provider configuration: environment for credentials, JSON for everything else.

PRECEDENCE (no new rules — this reuses the one the project already has)

    1. process environment / .env        keys, base URLs, chosen model names
    2. config/intelligence.json          optional overrides per provider/model
    3. conservative defaults here        so a fresh install starts cleanly

    Keys are read through `core.secrets.load_env()` + `os.environ`, never from
    the JSON file, so `config/intelligence.json` is safe to commit and share.

ZERO-CONFIGURATION BEHAVIOUR

    Nothing runs because a provider exists in this file. A provider is a
    candidate only when it is configured: a cloud provider needs its key, a
    local one needs an URL it can reach. With one Gemini key in `.env` the
    router has exactly one candidate and behaves like the old app. Add NVIDIA
    NIM or start Ollama and the router gains another fallback — that is the whole
    upgrade path.

MODEL CAPABILITIES ARE DECLARED, NOT GUESSED

    A configured model starts as text-only chat unless the JSON says otherwise.
    Claiming "this unknown local model can see images" because its name ends in
    "vl" would route real screenshots into a text model. When the JSON does not
    name a model, the provider's own list is used to pick a default, and the
    doctor output shows exactly which model that was.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping, Optional

from intelligence.providers import (
    PROVIDER_CLASSES,
    AnthropicProvider,
    GeminiProvider,
    OllamaProvider,
    OpenAICompatibleProvider,
    Provider,
    Transport,
    http_json,
)
from intelligence.types import CAPABILITIES, ModelSpec

from core.paths import USER_DATA_DIR

PROJECT_ROOT = USER_DATA_DIR
CONFIG_PATH = PROJECT_ROOT / "config" / "intelligence.json"


@dataclass(frozen=True)
class ProviderDefaults:
    label: str
    kind: str
    base_url: str
    key_env: str = ""
    base_env: str = ""
    model_env: str = ""
    models: tuple[str, ...] = ()
    capabilities: frozenset[str] = frozenset({"chat"})
    # True when picking the first listed model is reasonable (local servers,
    # Gemini flash). Cloud catalogues need an explicit *_MODEL instead.
    auto_select: bool = False


DEFAULTS: dict[str, ProviderDefaults] = {
    "gemini": ProviderDefaults(
        label="Google Gemini", kind="cloud",
        base_url="https://generativelanguage.googleapis.com",
        key_env="GEMINI_API_KEY", base_env="GEMINI_BASE_URL",
        model_env="GEMINI_MODEL",
        capabilities=frozenset({"chat", "tools", "vision", "reasoning"}),
        auto_select=True,
    ),
    "nvidia": ProviderDefaults(
        label="NVIDIA NIM", kind="cloud",
        base_url="https://integrate.api.nvidia.com/v1",
        key_env="NVIDIA_API_KEY", base_env="NVIDIA_BASE_URL",
        model_env="NVIDIA_MODEL",
        models=("nvidia/nemotron-3.5-lightning-30b-a3b",),
        capabilities=frozenset({"chat", "reasoning"}),
    ),
    "openai": ProviderDefaults(
        label="OpenAI", kind="cloud", base_url="https://api.openai.com/v1",
        key_env="OPENAI_API_KEY", base_env="OPENAI_BASE_URL",
        model_env="OPENAI_MODEL",
        capabilities=frozenset({"chat", "tools", "vision", "reasoning"}),
    ),
    "anthropic": ProviderDefaults(
        label="Anthropic Claude", kind="cloud", base_url="https://api.anthropic.com",
        key_env="ANTHROPIC_API_KEY", base_env="ANTHROPIC_BASE_URL",
        model_env="ANTHROPIC_MODEL",
        capabilities=frozenset({"chat", "tools", "vision", "reasoning"}),
    ),
    "openrouter": ProviderDefaults(
        label="OpenRouter", kind="cloud", base_url="https://openrouter.ai/api/v1",
        key_env="OPENROUTER_API_KEY", base_env="OPENROUTER_BASE_URL",
        model_env="OPENROUTER_MODEL",
    ),
    "ollama": ProviderDefaults(
        label="Ollama (local)", kind="local", base_url="http://127.0.0.1:11434",
        base_env="OLLAMA_BASE_URL", model_env="OLLAMA_MODEL",
        capabilities=frozenset({"chat", "tools"}), auto_select=True,
    ),
    "lmstudio": ProviderDefaults(
        label="LM Studio (local)", kind="local", base_url="http://127.0.0.1:1234/v1",
        base_env="LMSTUDIO_BASE_URL", model_env="LMSTUDIO_MODEL", auto_select=True,
    ),
    "custom": ProviderDefaults(
        label="Custom OpenAI-compatible", kind="cloud", base_url="",
        key_env="CUSTOM_LLM_API_KEY", base_env="CUSTOM_LLM_BASE_URL",
        model_env="CUSTOM_LLM_MODEL",
    ),
}

DEFAULT_PRIORITY = ("gemini", "nvidia", "openai", "anthropic", "openrouter",
                    "ollama", "lmstudio", "custom")


@dataclass
class Settings:
    providers: tuple[Provider, ...]
    priority: tuple[str, ...] = DEFAULT_PRIORITY
    source: str = ""
    warnings: list[str] = field(default_factory=list)

    def by_id(self) -> dict[str, Provider]:
        return {p.id: p for p in self.providers}

    def ordered(self) -> list[Provider]:
        order = {name: index for index, name in enumerate(self.priority)}
        return sorted(self.providers, key=lambda p: order.get(p.id, len(order)))


def _read_json(path: Path) -> tuple[dict, str | None]:
    if not path.exists():
        return {}, None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        return {}, f"{path.name} is not valid JSON ({exc}); using defaults"
    return (data, None) if isinstance(data, dict) else ({}, f"{path.name} must contain an object")


def _model_specs(raw: Mapping[str, object]) -> tuple[ModelSpec, ...]:
    specs: list[ModelSpec] = []
    for name, value in (raw or {}).items():
        if not isinstance(value, dict):
            continue
        caps = frozenset(str(c) for c in (value.get("capabilities") or ["chat"]))
        specs.append(ModelSpec(
            name=str(name),
            capabilities=caps & CAPABILITIES if caps else frozenset({"chat"}),
            input_per_mtok=float(value.get("input_per_mtok") or 0.0),
            output_per_mtok=float(value.get("output_per_mtok") or 0.0),
            context_tokens=int(value.get("context_tokens") or 0),
        ))
    return tuple(specs)


def _apply_json(overrides: dict, provider_id: str) -> dict:
    providers = overrides.get("providers") or {}
    entry = providers.get(provider_id) if isinstance(providers, dict) else None
    return entry if isinstance(entry, dict) else {}


def load_settings(*, path: Optional[Path] = None,
                  env: Optional[Mapping[str, str]] = None,
                  http: Transport = http_json) -> Settings:
    """Build every provider described by the environment and JSON overrides."""
    if env is None:
        try:
            from core.secrets import load_env
            load_env()
        except Exception:
            pass
        env = os.environ

    file_data, warning = _read_json(Path(path) if path else CONFIG_PATH)
    warnings = [warning] if warning else []

    raw_priority = file_data.get("priority")
    priority: tuple[str, ...] = DEFAULT_PRIORITY
    if isinstance(raw_priority, list) and raw_priority:
        priority = tuple(str(p) for p in raw_priority)

    providers: list[Provider] = []
    for provider_id, defaults in DEFAULTS.items():
        entry = _apply_json(file_data, provider_id)
        if entry.get("enabled") is False:
            continue

        base = str(env.get(defaults.base_env) or entry.get("base_url")
                   or defaults.base_url).rstrip("/")
        key = str(env.get(defaults.key_env) or "").strip() if defaults.key_env else ""
        hint = str(env.get(defaults.model_env) or entry.get("model")
                   or (defaults.models[0] if defaults.models else "")).strip()

        specs = _model_specs(entry.get("models") or {})

        # No JSON price/capability entry for the configured model: add it as a
        # chat model so the name is not silently ignored. The three named cloud
        # families are multimodal/text-tool-capable by product line, so their
        # declared defaults are used; an arbitrary OpenRouter id is text-only
        # until the JSON describes it, because its family is unknown.
        if hint and not any(spec.name == hint for spec in specs):
            caps = (defaults.capabilities
                    if provider_id in ("gemini", "nvidia", "openai", "anthropic", "ollama")
                    else frozenset({"chat"}))
            specs = specs + (ModelSpec(name=hint, capabilities=caps),)

        if not base:
            # A cloud provider with no key is simply "not configured"; the
            # custom endpoint has no default URL, so it is skipped until the
            # user names one — warning about an entry nobody enabled is noise.
            continue

        cls = PROVIDER_CLASSES[provider_id]
        kwargs: dict = dict(id=provider_id, label=defaults.label, kind=defaults.kind,
                            base_url=base, api_key=key, models=specs, http=http,
                            auto_select=defaults.auto_select,
                            default_capabilities=defaults.capabilities)
        if cls is OpenAICompatibleProvider and provider_id == "openrouter":
            kwargs["extra_headers"] = {"HTTP-Referer": "https://github.com/jarvis-nexus",
                                       "X-Title": "JARVIS"}
        if ts := entry.get("timeout"):
            kwargs["timeout"] = float(ts)

        provider = cls(**kwargs)
        provider.default_model_hint = hint          # type: ignore[attr-defined]
        providers.append(provider)

    return Settings(providers=tuple(providers), priority=priority,
                    source=str(Path(path) if path else CONFIG_PATH), warnings=warnings)


def describe(provider: Provider) -> str:
    """One honest line for status surfaces and the doctor table."""
    if not provider.configured:
        return "not configured"
    state = provider.health()
    if not state.ok:
        return f"unreachable: {state.detail}"
    models = ", ".join(state.models[:3]) or ", ".join(provider.candidate_models()[:3])
    return f"reachable ({models})" if models else "reachable"


__all__ = ["DEFAULTS", "DEFAULT_PRIORITY", "Settings", "load_settings", "describe",
           "AnthropicProvider", "GeminiProvider", "OllamaProvider",
           "OpenAICompatibleProvider"]
