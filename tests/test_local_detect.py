"""Local AI setup detection: Claude Code CLI (mocked subprocess), Ollama and LM Studio (mocked HTTP), the URL
policy still applies, and hosted mode never probes."""
import json
import subprocess

from starlette.testclient import TestClient

from undertone import config
from undertone.providers import detect, urlpolicy
from undertone.web.app import create_app

BASE = "http://127.0.0.1:8888"


class FakeRun:
    def __init__(self, outputs):
        self.outputs = outputs  # {"--version": (code, out), "auth": (code, out)}
        self.calls = []

    def __call__(self, args, **kw):
        self.calls.append((args, kw))
        key = "auth" if "auth" in args else "--version"
        code, out = self.outputs.get(key, (1, ""))
        return subprocess.CompletedProcess(args, code, out, "")


def test_claude_code_not_installed(monkeypatch):
    monkeypatch.setattr(detect, "which", lambda name: None)
    r = detect.claude_code()
    assert r["state"] == "not_installed" and r["fix"] == "install_claude"


def test_claude_code_signed_in_keeps_no_personal_data(monkeypatch):
    run = FakeRun({"--version": (0, "2.1.353 (Claude Code)\n"),
                   "auth": (0, json.dumps({"loggedIn": True, "authMethod": "claude.ai", "email": "me@example.com",
                                           "orgName": "Secret Org", "orgId": "abc"}))})
    monkeypatch.setattr(detect, "which", lambda name: "/usr/bin/claude" if name == "claude" else None)
    monkeypatch.setattr(detect, "run", run)
    r = detect.claude_code()
    assert r["state"] == "detected" and r["signed_in"] is True and r["version"] == "2.1.353 (Claude Code)"
    assert "example.com" not in json.dumps(r) and "Secret" not in json.dumps(r) and "abc" not in json.dumps(r)
    for args, kw in run.calls:  # never a shell, never waits for input, always a timeout
        assert args[0] == "/usr/bin/claude" and kw["stdin"] == subprocess.DEVNULL and kw["timeout"] and not kw.get("shell")
    assert [a[1:] for a, _ in run.calls] == [["--version"], ["auth", "status", "--json"]]


def test_claude_code_signed_out_and_broken(monkeypatch):
    monkeypatch.setattr(detect, "which", lambda name: "claude")
    monkeypatch.setattr(detect, "run", FakeRun({"--version": (0, "2.0.0"), "auth": (1, '{"loggedIn": false}')}))
    assert detect.claude_code()["fix"] == "sign_in_claude"

    def boom(*a, **k):
        raise subprocess.TimeoutExpired("claude", 8)
    monkeypatch.setattr(detect, "run", boom)
    r = detect.claude_code()
    assert r["state"] == "not_running" and r["fix"] == "reinstall_claude"


def test_ollama_states(monkeypatch, http):
    monkeypatch.setattr(detect, "which", lambda name: None)
    r = detect.ollama("http://127.0.0.1:11434/v1", "http://127.0.0.1:11434/v1")
    assert r["state"] == "not_installed" and r["fix"] == "install_ollama"  # no server, no binary
    monkeypatch.setattr(detect, "which", lambda name: "ollama" if name == "ollama" else None)
    assert detect.ollama("http://127.0.0.1:11434/v1", "http://127.0.0.1:11434/v1")["fix"] == "start_ollama"
    http.add("GET", "127.0.0.1:11434/api/tags", {"models": []})
    http.add("GET", "127.0.0.1:11434/api/version", {"version": "0.9.1"})
    r = detect.ollama("http://127.0.0.1:11434/v1", "http://127.0.0.1:11434/v1")
    assert r["state"] == "detected" and r["fix"] == "pull_model" and r["suggested_model"] == "qwen3:8b"
    http.routes.clear()
    http.add("GET", "127.0.0.1:11434/api/tags", {"models": [{"name": "qwen3:8b"}, {"name": "llama3.2:3b"}]})
    r = detect.ollama("http://127.0.0.1:11434/v1", "http://127.0.0.1:11434/v1")
    assert r["fix"] is None and r["models"] == ["qwen3:8b", "llama3.2:3b"]
    assert all(c["url"].startswith("http://127.0.0.1:11434/api/") and not c["follow_redirects"] for c in http.calls)


def test_lmstudio_loaded_and_unloaded(monkeypatch, http):
    monkeypatch.setattr(detect, "_lmstudio_installed", lambda: True)
    assert detect.lmstudio("http://127.0.0.1:1234/v1", "http://127.0.0.1:1234/v1")["fix"] == "start_lmstudio"
    http.add("GET", "127.0.0.1:1234/api/v0/models", {"data": [
        {"id": "qwen3-8b", "type": "llm", "state": "not-loaded"}, {"id": "nomic-embed", "type": "embeddings", "state": "loaded"}]})
    r = detect.lmstudio("http://127.0.0.1:1234/v1", "http://127.0.0.1:1234/v1")
    assert r["models"] == ["qwen3-8b"] and r["loaded"] == [] and r["fix"] == "load_model"
    http.routes.clear()
    http.add("GET", "127.0.0.1:1234/api/v0/models", {"data": [{"id": "qwen3-8b", "type": "llm", "state": "loaded"}]})
    r = detect.lmstudio("http://127.0.0.1:1234/v1", "http://127.0.0.1:1234/v1")
    assert r["state"] == "detected" and r["fix"] is None and r["loaded"] == ["qwen3-8b"]
    http.routes.clear()  # older LM Studio: only the OpenAI-compatible list
    http.add("GET", "127.0.0.1:1234/v1/models", {"data": [{"id": "some-model"}]})
    r = detect.lmstudio("http://127.0.0.1:1234/v1", "http://127.0.0.1:1234/v1")
    assert r["state"] == "detected" and r["models"] == ["some-model"]


def test_url_policy_still_applies_to_detection(monkeypatch, http):
    monkeypatch.setattr(urlpolicy, "resolve", lambda host, port, proto=0: [(2, 1, 6, "", ("93.184.216.34", port))])
    r = detect.ollama("http://example.com:11434/v1", "http://127.0.0.1:11434/v1")
    assert r["fix"] == "url_blocked" and not http.calls  # a public plain-http host is refused before any request
    monkeypatch.setattr(urlpolicy, "resolve", lambda host, port, proto=0: [(2, 1, 6, "", ("169.254.169.254", port))])
    assert detect.lmstudio("http://metadata.internal/v1", "http://127.0.0.1:1234/v1")["fix"] == "url_blocked"
    assert not http.calls


def test_hosted_mode_never_probes(monkeypatch, http):
    called = []
    monkeypatch.setattr(detect, "which", lambda name: called.append(name))
    monkeypatch.setattr(detect, "run", lambda *a, **k: called.append(a))
    out = detect.detect(config.DEFAULT_SETTINGS, hosted=True)
    assert {v["state"] for v in out.values()} == {"hosted"} and not called and not http.calls


def test_detect_endpoint_is_owner_only(data_dir, monkeypatch, http):
    monkeypatch.setattr(detect, "which", lambda name: None)
    monkeypatch.setattr(detect, "_lmstudio_installed", lambda: False)
    app = create_app()
    c = TestClient(app, base_url=BASE, client=("127.0.0.1", 1))
    assert c.get("/api/providers-detect").status_code == 401
    c.get(f"/?token={app.state.security.launch_token}", follow_redirects=False)
    r = c.get("/api/providers-detect").json()
    assert r["hosted"] is False and set(r["results"]) == {"claude_code", "ollama", "lmstudio"}
    assert r["results"]["ollama"]["state"] == "not_installed"
    one = c.get("/api/providers-detect?only=ollama").json()
    assert set(one["results"]) == {"ollama"}
    assert c.get("/api/providers-detect?only=openai").status_code == 404
