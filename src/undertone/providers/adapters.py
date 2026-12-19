"""Concrete adapters: Anthropic Messages API, OpenAI-compatible chat completions, Google Gemini."""
from __future__ import annotations

import json

from undertone.providers.base import Completion, Provider, ProviderError, status_error

ANTHROPIC_VERSION = "2026-10-21"


class AnthropicProvider(Provider):
    def _complete(self, system, user, *, schema, max_tokens):
        body = {
            "model": self.model,
            "max_tokens": max_tokens,
            "system": system,
            "messages": [{"role": "user", "content": user}],
            # Classification work: keep thinking cheap.
            "output_config": {"effort": "low"},
        }
        if schema and not self.settings.get("_no_schema"):
            body["output_config"]["format"] = {"type": "json_schema", "schema": schema}
        r = self.http("POST", f"{self.base_url}/v1/messages", timeout=self.timeout, json_body=body, headers={
            "x-api-key": self.api_key or "", "anthropic-version": ANTHROPIC_VERSION,
        })
        if r.status == 400 and schema and "format" in r.text() and not self.settings.get("_no_schema"):
            # Older model without structured outputs: retry once with plain JSON instructions.
            self.settings["_no_schema"] = True
            return self._complete(system, user, schema=None, max_tokens=max_tokens)
        if r.status != 200:
            raise status_error(r.status, r.text(), r.header("retry-after"), "Anthropic")
        data = r.json() or {}
        if data.get("stop_reason") == "refusal":
            raise ProviderError("the model declined this request (refusal)")
        text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
        if data.get("stop_reason") == "max_tokens" and not text.strip().endswith(("}", "]")):
            raise ProviderError("the reply was cut off (max_tokens); lower the batch size", retryable=False)
        usage = data.get("usage") or {}
        return Completion(text, usage.get("input_tokens", 0), usage.get("output_tokens", 0), data.get("model", self.model))

    def list_models(self):
        self.check_url()
        r = self.http("GET", f"{self.base_url}/v1/models?limit=100", timeout=20, headers={
            "x-api-key": self.api_key or "", "anthropic-version": ANTHROPIC_VERSION})
        if r.status != 200:
            raise status_error(r.status, r.text(), None, "Anthropic")
        return [m["id"] for m in (r.json() or {}).get("data", [])]


class OpenAICompatProvider(Provider):
    """OpenAI, OpenRouter, Groq, Together, DeepSeek, Mistral, Ollama, LM Studio, any compatible server."""

    def _headers(self):
        h = {}
        if self.api_key:
            h["Authorization"] = f"Bearer {self.api_key}"
        if self.spec.id == "openrouter":
            h["X-Title"] = "undertone"
        return h

    def _complete(self, system, user, *, schema, max_tokens):
        body = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "max_tokens": max_tokens,
        }
        mode = self.settings.get("json_mode", self.spec.json_mode)
        if self.settings.get("_no_json_mode"):
            mode = None
        if mode == "json_object":
            body["response_format"] = {"type": "json_object"}
        elif mode == "json_schema" and schema:
            body["response_format"] = {"type": "json_schema",
                                       "json_schema": {"name": "result", "schema": schema, "strict": False}}
        r = self.http("POST", f"{self.base_url}/chat/completions", timeout=self.timeout,
                        json_body=body, headers=self._headers())
        if r.status in (400, 422) and "response_format" in body and not self.settings.get("_no_json_mode"):
            self.settings["_no_json_mode"] = True
            return self._complete(system, user, schema=schema, max_tokens=max_tokens)
        if r.status != 200:
            raise status_error(r.status, r.text(), r.header("retry-after"), self.spec.label)
        data = r.json() or {}
        choices = data.get("choices") or []
        if not choices:
            raise ProviderError(f"{self.spec.label} returned no choices", retryable=True)
        msg = choices[0].get("message") or {}
        text = msg.get("content") or ""
        if isinstance(text, list):  # some servers return content parts
            text = "".join(p.get("text", "") for p in text if isinstance(p, dict))
        usage = data.get("usage") or {}
        return Completion(text, usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0),
                          data.get("model", self.model))

    def list_models(self):
        self.check_url()
        r = self.http("GET", f"{self.base_url}/models", timeout=20, headers=self._headers())
        if r.status != 200:
            raise status_error(r.status, r.text(), None, self.spec.label)
        data = r.json() or {}
        items = data.get("data", data if isinstance(data, list) else [])
        return sorted({m.get("id") for m in items if isinstance(m, dict) and m.get("id")})


class GeminiProvider(Provider):
    def _complete(self, system, user, *, schema, max_tokens):
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {"responseMimeType": "application/json", "maxOutputTokens": max_tokens},
        }
        url = f"{self.base_url}/models/{self.model}:generateContent"
        r = self.http("POST", url, timeout=self.timeout, json_body=body,
                        headers={"x-goog-api-key": self.api_key or ""})
        if r.status != 200:
            raise status_error(r.status, r.text(), r.header("retry-after"), "Gemini")
        data = r.json() or {}
        cands = data.get("candidates") or []
        if not cands:
            reason = (data.get("promptFeedback") or {}).get("blockReason")
            raise ProviderError(f"Gemini returned no answer{f' ({reason})' if reason else ''}")
        parts = (cands[0].get("content") or {}).get("parts") or []
        text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        usage = data.get("usageMetadata") or {}
        return Completion(text, usage.get("promptTokenCount", 0), usage.get("candidatesTokenCount", 0), self.model)

    def list_models(self):
        self.check_url()
        r = self.http("GET", f"{self.base_url}/models?pageSize=200", timeout=20,
                        headers={"x-goog-api-key": self.api_key or ""})
        if r.status != 200:
            raise status_error(r.status, r.text(), None, "Gemini")
        out = []
        for m in (r.json() or {}).get("models", []):
            if "generateContent" in (m.get("supportedGenerationMethods") or []):
                out.append(m["name"].split("/", 1)[-1])
        return out


class ClaudeCodeProvider(Provider):
    """No API: analysis happens in Claude Code subagents via export-pending / import-analysis."""

    def check_ready(self):
        raise ProviderError("Claude Code mode has no API. Export batches and run the /playlist skill "
                            "in Claude Code, then import the results.")

    def _complete(self, system, user, *, schema, max_tokens):  # pragma: no cover
        self.check_ready()


def parse_json_text(text: str):
    """Exposed for adapters that want strict parsing; analysis uses repair_json."""
    return json.loads(text)
