import json
import os

import pytest

from undertone import config, keystore, providers
from undertone.providers import ProviderError

SECRET = "sk-test-SECRET-1234567890"


def make(pid, http, settings=None, key=SECRET):
    if key:
        keystore.set_key(pid, key)
    s = config.load_settings()
    if settings:
        s["providers"] = {pid: settings}
    return providers.get(pid, s, sleep=lambda x: None)


def anthropic_ok(text, **extra):
    return {"content": [{"type": "thinking", "thinking": ""}, {"type": "text", "text": text}],
            "usage": {"input_tokens": 11, "output_tokens": 7}, "model": "claude-sonnet-5-5", "stop_reason": "end_turn",
            **extra}


def test_anthropic_request_shape(data_dir, http):
    http.add("POST", "api.anthropic.com/v1/messages", anthropic_ok('{"tracks": []}'))
    p = make("anthropic", http)
    c = p.complete("sys", "user", schema={"type": "object"}, max_tokens=500)
    assert c.text == '{"tracks": []}' and c.input_tokens == 11 and c.output_tokens == 7
    call = http.calls[0]
    assert call["headers"]["x-api-key"] == SECRET
    assert call["headers"]["anthropic-version"] == "2026-10-21"
    body = call["body"]
    assert body["model"] == "claude-sonnet-5-5" and body["system"] == "sys" and body["max_tokens"] == 500
    assert body["output_config"]["format"]["type"] == "json_schema"
    assert "temperature" not in body


def test_anthropic_retries_429_then_succeeds(data_dir, http):
    http.add("POST", "/v1/messages", (429, {"error": "rate"}, {"retry-after": "2"}), (529, {}), anthropic_ok("{}"))
    p = make("anthropic", http)
    sleeps = []
    p.sleep = sleeps.append
    assert p.complete("s", "u").text == "{}"
    assert len(http.calls) == 3 and sleeps[0] == pytest.approx(2, rel=0.2)


def test_anthropic_errors_never_leak_key(data_dir, http):
    http.add("POST", "/v1/messages", (401, {"error": {"message": f"invalid x-api-key {SECRET}"}}))
    p = make("anthropic", http)
    with pytest.raises(ProviderError) as e:
        p.complete("s", "u")
    assert SECRET not in str(e.value) and "rejected the API key" in str(e.value)
    assert len(http.calls) == 1  # 401 is not retried
    assert SECRET not in repr(p)


def test_anthropic_refusal_and_schema_fallback(data_dir, http):
    http.add("POST", "/v1/messages", (400, {"error": {"message": "output_config.format not supported"}}),
             anthropic_ok('{"a":1}'), anthropic_ok("", stop_reason="refusal"))
    p = make("anthropic", http)
    assert p.complete("s", "u", schema={"type": "object"}).text == '{"a":1}'
    assert "format" not in http.calls[1]["body"]["output_config"]
    with pytest.raises(ProviderError, match="declined"):
        p.complete("s", "u")


def openai_ok(text):
    return {"choices": [{"message": {"content": text}}], "usage": {"prompt_tokens": 5, "completion_tokens": 3}, "model": "m"}


@pytest.mark.parametrize("pid,host", [("openai", "api.openai.com/v1"), ("openrouter", "openrouter.ai/api/v1"),
                                      ("groq", "api.groq.com/openai/v1"), ("deepseek", "api.deepseek.com/v1"),
                                      ("mistral", "api.mistral.ai/v1"), ("together", "api.together.xyz/v1")])
def test_openai_compatible_presets(data_dir, http, pid, host):
    http.add("POST", f"{host}/chat/completions", openai_ok("{}"))
    p = make(pid, http, {"model": "some-model"})
    c = p.complete("sys", "user")
    call = http.calls[0]
    assert call["headers"]["Authorization"] == f"Bearer {SECRET}"
    assert call["body"]["response_format"] == {"type": "json_object"}
    assert call["body"]["messages"][0] == {"role": "system", "content": "sys"}
    assert c.input_tokens == 5


def test_openai_drops_response_format_when_unsupported(data_dir, http):
    http.add("POST", "/chat/completions", (400, {"error": "response_format is not supported"}),
             {"choices": [{"message": {"content": [{"type": "text", "text": "{\"ok\":true}"}]}}]})
    p = make("openai", http, {"model": "m"})
    assert p.complete("s", "u").text == '{"ok":true}'
    assert "response_format" not in http.calls[1]["body"]


def test_needs_model_and_key(data_dir, http):
    p = make("openai", http, key=None)
    with pytest.raises(ProviderError, match="API key"):
        p.complete("s", "u")
    p2 = make("openai", http)  # key but no model chosen
    with pytest.raises(ProviderError, match="model"):
        p2.complete("s", "u")


def test_ollama_and_lmstudio_are_local_and_keyless(data_dir, http):
    http.add("POST", "127.0.0.1:11434/v1/chat/completions", openai_ok("{}"))
    http.add("POST", "127.0.0.1:1234/v1/chat/completions", openai_ok("{}"))
    o = make("ollama", http, {"model": "llama3"}, key=None)
    o.complete("s", "u")
    assert "Authorization" not in http.calls[0]["headers"]
    assert o.price() == (0.0, 0.0)
    lm = make("lmstudio", http, {"model": "qwen"}, key=None)
    lm.complete("s", "u", schema={"type": "object"})
    assert http.calls[1]["body"]["response_format"]["type"] == "json_schema"


def test_gemini_uses_header_not_query_key(data_dir, http):
    http.add("POST", "generativelanguage.googleapis.com/v1beta/models/gemini-x:generateContent", {
        "candidates": [{"content": {"parts": [{"text": "thinking", "thought": True}, {"text": "{\"a\":2}"}]}}],
        "usageMetadata": {"promptTokenCount": 9, "candidatesTokenCount": 4}})
    p = make("gemini", http, {"model": "gemini-x"})
    c = p.complete("sys", "user")
    call = http.calls[0]
    assert SECRET not in call["url"] and call["headers"]["x-goog-api-key"] == SECRET
    assert call["body"]["generationConfig"]["responseMimeType"] == "application/json"
    assert c.text == '{"a":2}' and c.input_tokens == 9


def test_list_models(data_dir, http):
    http.add("GET", "api.openai.com/v1/models", {"data": [{"id": "b"}, {"id": "a"}]})
    http.add("GET", "generativelanguage.googleapis.com/v1beta/models", {"models": [
        {"name": "models/g1", "supportedGenerationMethods": ["generateContent"]},
        {"name": "models/embed", "supportedGenerationMethods": ["embedContent"]}]})
    assert make("openai", http, {"model": "m"}).list_models() == ["a", "b"]
    assert make("gemini", http, {"model": "m"}).list_models() == ["g1"]


def test_claude_code_mode_has_no_api(data_dir):
    p = providers.get("claude_code")
    with pytest.raises(ProviderError, match="Claude Code"):
        p.complete("s", "u")


def test_keystore_file_fallback_is_private_and_hidden(data_dir):
    keystore.set_key("openai", SECRET)
    path = data_dir / "secrets.json"
    assert json.loads(path.read_text())["openai"] == {"key": SECRET, "url": "https://api.openai.com/v1"}
    if os.name == "posix":
        assert (path.stat().st_mode & 0o777) == 0o600
    listing = json.dumps(providers.public_list())
    assert SECRET not in listing
    assert next(p for p in providers.public_list() if p["id"] == "openai")["has_key"] is True
    keystore.delete_key("openai")
    assert not keystore.has_key("openai")


def test_user_price_override(data_dir):
    s = config.load_settings()
    s["providers"] = {"openai": {"model": "m", "price_in": "0.5", "price_out": 2}}
    assert providers.get("openai", s).price() == (0.5, 2.0)
    assert providers.get("openai", config.load_settings()).price() is None
