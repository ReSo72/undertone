import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from undertone import keystore, net, storage  # noqa: E402
from undertone.net import Response  # noqa: E402


@pytest.fixture(autouse=True)
def _reset_process_flags():
    from undertone.providers import urlpolicy
    urlpolicy.hosted_mode = False
    yield
    urlpolicy.hosted_mode = False


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    d = tmp_path / "data"
    monkeypatch.setenv("UNDERTONE_DATA", str(d))
    monkeypatch.delenv("SPOTIFY_CLIENT_ID", raising=False)
    storage.reset_init_cache()
    keystore._keyring_state["mod"] = None  # never touch the real OS keyring in tests
    yield d
    storage.reset_init_cache()
    keystore._keyring_state.clear()


@pytest.fixture
def demo(data_dir):
    """A synthetic library (same generator as the screenshots)."""
    spec = importlib.util.spec_from_file_location("make_demo_data", ROOT / "scripts" / "make_demo_data.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.main(str(data_dir), n=120, seed=3)
    storage.reset_init_cache()
    return data_dir


class FakeHTTP:
    """Route table for undertone.net.transport. Records every request."""

    def __init__(self):
        self.routes = []
        self.calls = []

    def add(self, method, url_part, *responses):
        self.routes.append([method, url_part, list(responses)])
        return self

    def __call__(self, method, url, headers, body, timeout, follow_redirects=True, max_bytes=None):
        parsed = None
        if body:
            try:
                parsed = json.loads(body)
            except (ValueError, UnicodeDecodeError):
                parsed = body
        self.calls.append({"method": method, "url": url, "headers": headers, "body": parsed, "raw": body,
                           "follow_redirects": follow_redirects})
        for route in self.routes:
            m, part, responses = route
            if m == method and part in url:
                r = responses[0] if len(responses) == 1 else responses.pop(0)
                if callable(r):
                    r = r(method, url, headers, parsed)
                status, payload, hdrs = (r + ({},))[:3] if isinstance(r, tuple) else (200, r, {})
                raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
                return Response(status, hdrs, raw)
        return Response(404, {}, b'{"error":"no fake route"}')


@pytest.fixture
def http(monkeypatch):
    fake = FakeHTTP()
    monkeypatch.setattr(net, "transport", fake)
    return fake
