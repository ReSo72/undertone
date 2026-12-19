"""AI provider registry.

Every provider implements ``complete(system, user, schema=..., max_tokens=...)``
returning a :class:`Completion`. Keys come from :mod:`undertone.keystore` and are
only ever sent to the provider's own base URL.
"""
from __future__ import annotations

from undertone import config, keystore
from undertone.providers.adapters import (AnthropicProvider, ClaudeCodeProvider, GeminiProvider,
                                         OpenAICompatProvider)
from undertone.providers.base import Completion, Provider, ProviderError, ProviderSpec, retry_call

__all__ = ["Completion", "Provider", "ProviderError", "ProviderSpec", "retry_call", "SPECS", "get", "spec",
           "public_list"]

SPECS: dict[str, ProviderSpec] = {s.id: s for s in [
    ProviderSpec("anthropic", "Anthropic (Claude)", "anthropic", base_url="https://api.anthropic.com",
                 default_model="claude-sonnet-5-5",
                 suggested_models=["claude-sonnet-5-5", "claude-opus-5-5", "claude-haiku-5-5"],
                 key_url="https://console.anthropic.com/settings/keys",
                 pricing={"claude-opus-5-5": (4.0, 20.0), "claude-sonnet-5-5": (2.0, 10.0),
                          "claude-haiku-5-5": (0.10, 0.50)}),
    ProviderSpec("openai", "OpenAI", "openai", base_url="https://api.openai.com/v1",
                 key_url="https://platform.openai.com/api-keys"),
    ProviderSpec("openrouter", "OpenRouter", "openai", base_url="https://openrouter.ai/api/v1",
                 key_url="https://openrouter.ai/keys"),
    ProviderSpec("groq", "Groq", "openai", base_url="https://api.groq.com/openai/v1",
                 key_url="https://console.groq.com/keys"),
    ProviderSpec("together", "Together AI", "openai", base_url="https://api.together.xyz/v1",
                 key_url="https://api.together.ai/settings/api-keys"),
    ProviderSpec("deepseek", "DeepSeek", "openai", base_url="https://api.deepseek.com/v1",
                 key_url="https://platform.deepseek.com/api_keys"),
    ProviderSpec("mistral", "Mistral", "openai", base_url="https://api.mistral.ai/v1",
                 key_url="https://console.mistral.ai/api-keys"),
    ProviderSpec("gemini", "Google Gemini", "gemini",
                 base_url="https://generativelanguage.googleapis.com/v1beta",
                 key_url="https://aistudio.google.com/apikey"),
    ProviderSpec("ollama", "Ollama (local)", "openai", needs_key=False, local=True,
                 base_url="http://127.0.0.1:11434/v1", json_mode="json_object"),
    ProviderSpec("lmstudio", "LM Studio (local)", "openai", needs_key=False, local=True,
                 base_url="http://127.0.0.1:1234/v1", json_mode="json_schema"),
    ProviderSpec("custom", "Other OpenAI-compatible", "openai", needs_key=False,
                 base_url=""),  # no default: the user enters it and it always goes through urlpolicy
    ProviderSpec("claude_code", "Claude Code subagents (no key)", "claude_code", needs_key=False,
                 local=True, json_mode=None),
]}

_KINDS = {"anthropic": AnthropicProvider, "openai": OpenAICompatProvider, "gemini": GeminiProvider,
          "claude_code": ClaudeCodeProvider}


def spec(provider_id: str) -> ProviderSpec:
    if provider_id not in SPECS:
        raise ProviderError(f"unknown provider '{provider_id}'")
    return SPECS[provider_id]


def get(provider_id: str | None = None, settings: dict | None = None, **kw) -> Provider:
    settings = settings or config.load_settings()
    pid = provider_id or settings.get("provider") or "anthropic"
    s = spec(pid)
    pset = dict((settings.get("providers") or {}).get(pid) or {})
    base_url = pset.get("base_url") or s.base_url
    key = keystore.get_key(pid, base_url) if s.kind != "claude_code" else None
    return _KINDS[s.kind](s, pset, key, **kw)


def public_list(settings: dict | None = None) -> list[dict]:
    """Registry + per-provider configuration for the UI. Never includes keys."""
    settings = settings or config.load_settings()
    out = []
    for pid, s in SPECS.items():
        pset = (settings.get("providers") or {}).get(pid) or {}
        item = s.public()
        item.update({
            "model": pset.get("model") or s.default_model,
            "base_url": pset.get("base_url") or s.base_url,
            "price_in": pset.get("price_in"), "price_out": pset.get("price_out"),
            "has_key": keystore.has_key(pid, pset.get("base_url") or s.base_url) if s.needs_key or pid == "custom"
            else False,
            "active": settings.get("provider") == pid,
        })
        out.append(item)
    return out
