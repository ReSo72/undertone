"""Tiny stdlib HTTP layer with a swappable transport (tests replace it)."""
from __future__ import annotations

import json
import socket
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

from undertone import __version__

UA = f"undertone/{__version__} (+local personal playlist tool)"


@dataclass
class Response:
    status: int
    headers: dict = field(default_factory=dict)
    body: bytes = b""

    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")

    def json(self):
        raw = self.text()
        return json.loads(raw) if raw else None

    def header(self, name: str, default=None):
        name = name.lower()
        for k, v in self.headers.items():
            if k.lower() == name:
                return v
        return default


MAX_RESPONSE = 16 * 1024 * 1024  # never buffer more than this from any server


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Return 3xx responses as-is instead of following them (used for AI provider calls,
    so an API key can never be forwarded to another host by a redirect)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_no_redirect_opener = urllib.request.build_opener(_NoRedirect)


def _read_capped(fp, limit):
    data = fp.read(limit + 1)
    if len(data) > limit:
        raise ValueError("response too large")
    return data


def _urllib_transport(method: str, url: str, headers: dict, body: bytes | None, timeout: float, *,
                      follow_redirects: bool = True, max_bytes: int = MAX_RESPONSE) -> Response:
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    opener = urllib.request.urlopen if follow_redirects else _no_redirect_opener.open
    try:
        with opener(req, timeout=timeout) as r:
            return Response(r.status, dict(r.headers), _read_capped(r, max_bytes))
    except urllib.error.HTTPError as e:
        try:
            raw = _read_capped(e, max_bytes) if e.fp else b""
        except ValueError:
            raw = b""
        return Response(e.code, dict(e.headers or {}), raw)
    except ValueError:
        return Response(0, {}, b"response too large")
    except (urllib.error.URLError, TimeoutError, ConnectionError, socket.timeout, OSError) as e:
        return Response(0, {}, str(getattr(e, "reason", e)).encode())


# Replace in tests: undertone.net.transport = fake
transport = _urllib_transport


def request(method: str, url: str, *, headers: dict | None = None, json_body=None, form=None,
            data: bytes | None = None, timeout: float = 30, follow_redirects: bool = True,
            max_bytes: int = MAX_RESPONSE) -> Response:
    headers = dict(headers or {})
    headers.setdefault("User-Agent", UA)
    body = data
    has_ct = any(k.lower() == "content-type" for k in headers)  # a caller's type wins (e.g. JSON:API)
    if json_body is not None:
        body = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
        if not has_ct:
            headers["Content-Type"] = "application/json"
    elif form is not None:
        body = urllib.parse.urlencode(form).encode()
        if not has_ct:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
    return transport(method, url, headers, body, timeout, follow_redirects=follow_redirects, max_bytes=max_bytes)


def http_json(url, method="GET", data=None, headers=None, form=False, timeout=30):
    """Compatibility helper: (status, parsed_json_or_text, headers). Never raises on HTTP errors."""
    r = request(method, url, headers=headers, timeout=timeout,
                **({"form": data} if form else {"json_body": data} if data is not None else {}))
    if r.status == 0:
        return 0, r.text(), {}
    try:
        return r.status, r.json(), r.headers
    except json.JSONDecodeError:
        return r.status, r.text(), r.headers
