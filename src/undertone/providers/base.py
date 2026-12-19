"""Provider interface shared by every AI backend."""
from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass, field


class ProviderError(Exception):
    """An AI call failed. ``retryable`` errors are retried with backoff."""

    def __init__(self, message, status=None, retryable=False, retry_after=None):
        super().__init__(message)
        self.status = status
        self.retryable = retryable
        self.retry_after = retry_after


@dataclass
class Completion:
    text: str
    input_tokens: int = 0
    output_tokens: int = 0
    model: str = ""


@dataclass
class ProviderSpec:
    id: str
    label: str
    kind: str                   # anthropic | openai | gemini | claude_code
    needs_key: bool = True
    base_url: str = ""
    default_model: str = ""
    suggested_models: list = field(default_factory=list)
    local: bool = False         # runs on this machine (no data leaves it)
    json_mode: str | None = "json_object"   # openai-compatible response_format flavour
    key_url: str = ""           # where users get a key
    # USD per 1M tokens (input, output) for known models; users can override in settings
    pricing: dict = field(default_factory=dict)

    def public(self) -> dict:
        return {
            "id": self.id, "label": self.label, "kind": self.kind, "needs_key": self.needs_key,
            "base_url": self.base_url, "default_model": self.default_model,
            "suggested_models": self.suggested_models, "local": self.local, "key_url": self.key_url,
            "pricing": self.pricing,
        }


def retry_call(fn, attempts=5, base_delay=1.5, max_delay=60, sleep=time.sleep, on_retry=None):
    """Run ``fn()``; retry ProviderError(retryable) with exponential backoff + jitter, honouring Retry-After."""
    last = None
    for attempt in range(attempts):
        try:
            return fn()
        except ProviderError as e:
            last = e
            if not e.retryable or attempt == attempts - 1:
                raise
            delay = e.retry_after if e.retry_after is not None else base_delay * (2 ** attempt)
            delay = min(max_delay, delay) * (0.85 + random.random() * 0.3)
            if on_retry:
                on_retry(attempt + 1, delay, e)
            sleep(delay)
    raise last  # pragma: no cover


def status_error(status: int, body_text: str = "", retry_after_header=None, provider="provider") -> ProviderError:
    """Map an HTTP failure to a generic ProviderError. The response body is never echoed (it could
    reflect secrets or be used to probe other servers), and connection failures all read the same."""
    retry_after = None
    if retry_after_header:
        try:
            retry_after = float(retry_after_header)
            if not math.isfinite(retry_after) or retry_after < 0:
                retry_after = None
        except ValueError:
            retry_after = None
    if status == 0:
        return ProviderError(f"could not reach {provider}", 0, retryable=True)
    if status in (401, 403):
        return ProviderError(f"{provider} rejected the API key ({status})", status)
    if status == 404:
        return ProviderError(f"{provider}: model or endpoint not found (404)", status)
    if 300 <= status < 400:
        return ProviderError(f"{provider} answered with a redirect ({status}); check the server URL", status)
    if status in (408, 409, 425, 429, 500, 502, 503, 504, 529):
        return ProviderError(f"{provider} is busy ({status})", status, retryable=True, retry_after=retry_after)
    return ProviderError(f"{provider} returned an error ({status})", status)


class Provider:
    """Base class. Subclasses implement ``_complete``."""

    def __init__(self, spec: ProviderSpec, settings: dict | None = None, api_key: str | None = None,
                 sleep=time.sleep, timeout: float = 180):
        self.spec = spec
        self.settings = settings or {}
        self.api_key = api_key
        self.model = self.settings.get("model") or spec.default_model
        self.base_url = (self.settings.get("base_url") or spec.base_url).rstrip("/")
        self.sleep = sleep
        self.timeout = timeout

    def __repr__(self):  # never include the key
        return f"<{type(self).__name__} {self.spec.id} model={self.model!r}>"

    def check_url(self):
        from undertone.providers import urlpolicy
        if self.spec.kind in ("anthropic", "openai", "gemini"):  # HTTP adapters
            urlpolicy.check(self.spec.id, self.base_url, self.spec.base_url)  # re-checked: DNS can change

    def check_ready(self):
        self.check_url()
        if self.spec.needs_key and not self.api_key:
            raise ProviderError(f"no API key saved for {self.spec.label} (keys are cleared when the server URL changes)")
        if not self.model:
            raise ProviderError(f"choose a model for {self.spec.label} in Settings")

    def http(self, method, url, **kw):
        """Provider HTTP call: never follows redirects (a key must not reach another host), capped size."""
        from undertone import net
        return net.request(method, url, follow_redirects=False, max_bytes=8 * 1024 * 1024, **kw)

    def complete(self, system: str, user: str, *, schema: dict | None = None, max_tokens: int = 8000,
                 on_retry=None) -> Completion:
        self.check_ready()
        return retry_call(lambda: self._complete(system, user, schema=schema, max_tokens=max_tokens),
                          sleep=self.sleep, on_retry=on_retry)

    def _complete(self, system, user, *, schema, max_tokens) -> Completion:  # pragma: no cover
        raise NotImplementedError

    def list_models(self) -> list[str]:
        return list(self.spec.suggested_models)

    def price(self) -> tuple[float, float] | None:
        """(input, output) USD per 1M tokens, if known or user-supplied."""
        pi, po = self.settings.get("price_in"), self.settings.get("price_out")
        if pi not in (None, "") and po not in (None, ""):
            try:
                a, b = float(pi), float(po)
                if math.isfinite(a) and math.isfinite(b) and a >= 0 and b >= 0:
                    return a, b
            except ValueError:
                pass
        if self.spec.local:
            return 0.0, 0.0
        return tuple(self.spec.pricing[self.model]) if self.model in self.spec.pricing else None
