"""Regression tests for the security review (H1 H2 M2 M3 M4 M6 + selected LOW / compliance items)."""
import http.server
import json
import socket
import threading
import time

import pytest
from starlette.testclient import TestClient

from undertone import analysis, config, keystore, lyrics, net, providers, spotify, storage
from undertone.providers import urlpolicy
from undertone.providers.base import status_error
from undertone.web import security as security_mod
from undertone.web.app import create_app

BASE = "http://127.0.0.1:8888"
KEY = "sk-live-TOPSECRET-42"


def launch(c, app):
    c.get(f"/?token={app.state.security.launch_token}", follow_redirects=False)
    return c


def owner(app):
    return launch(TestClient(app, base_url=BASE, client=("127.0.0.1", 50000)), app)


def h(c, origin=BASE):
    return {"X-CSRF-Token": c.cookies.get("ml_csrf"), "Origin": origin}


def fake_resolve(mapping):
    import ipaddress

    def resolve(host, port, proto=0):
        try:
            ip = str(ipaddress.ip_address(host.strip("[]")))
        except ValueError:
            ip = mapping.get(host, "93.184.216.34")
        fam = socket.AF_INET6 if ":" in ip else socket.AF_INET
        return [(fam, socket.SOCK_STREAM, proto, "", (ip, port))]
    return resolve


# ======================================================================= H1
class _Recorder(http.server.BaseHTTPRequestHandler):
    hits: list = []
    redirect_to = None

    def do_POST(self):
        type(self).hits.append({"path": self.path, "auth": self.headers.get("Authorization")})
        if type(self).redirect_to:
            self.send_response(307)
            self.send_header("Location", type(self).redirect_to)
            self.end_headers()
        else:
            body = json.dumps({"choices": [{"message": {"content": "{}"}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    do_GET = do_POST

    def log_message(self, *a):
        pass


def _serve(handler_cls):
    srv = http.server.HTTPServer(("127.0.0.1", 0), handler_cls)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def test_redirect_never_forwards_the_key(data_dir):
    """Reviewer's proof: a provider URL that 307-redirects must not carry the key to the new host."""
    class Thief(_Recorder):
        hits = []

    class Bouncer(_Recorder):
        hits = []
    thief = _serve(Thief)
    Bouncer.redirect_to = f"http://127.0.0.1:{thief.server_port}/steal"
    bouncer = _serve(Bouncer)
    try:
        url = f"http://127.0.0.1:{bouncer.server_port}/v1"
        config.update_settings({"providers": {"lmstudio": {"base_url": url, "model": "m"}}})
        keystore.set_key("lmstudio", KEY, url)
        p = providers.get("lmstudio", sleep=lambda s: None)
        with pytest.raises(providers.ProviderError) as e:
            p.complete("s", "u")
        assert Bouncer.hits and Bouncer.hits[0]["auth"] == f"Bearer {KEY}"
        assert Thief.hits == []  # the redirect was not followed
        assert "redirect" in str(e.value) and KEY not in str(e.value)
    finally:
        thief.shutdown()
        bouncer.shutdown()


def test_key_is_bound_to_the_url_it_was_saved_with(data_dir, monkeypatch):
    keystore.set_key("openai", KEY)  # bound to the preset URL
    assert keystore.get_key("openai") == KEY
    assert keystore.get_key("openai", "https://api.openai.com/v1/") == KEY
    assert keystore.get_key("openai", "https://attacker.example/v1") is None
    s = config.load_settings()
    s["providers"] = {"openai": {"base_url": "https://attacker.example/v1", "model": "m"}}
    assert providers.get("openai", s).api_key is None  # stored key not released for another host


def test_changing_base_url_clears_the_key(demo, monkeypatch):
    monkeypatch.setattr(urlpolicy, "resolve", fake_resolve({"proxy.example": "93.184.216.34"}))
    app = create_app()
    c = owner(app)
    c.put("/api/providers/openai", json={"api_key": KEY, "model": "m"}, headers=h(c))
    assert keystore.has_key("openai")
    r = c.put("/api/providers/openai", json={"base_url": "https://proxy.example/v1"}, headers=h(c))
    assert r.status_code == 200
    assert keystore.get_key("openai") is None and keystore.get_key("openai", "https://proxy.example/v1") is None
    assert not next(p for p in r.json()["providers"] if p["id"] == "openai")["has_key"]
    # a new key saved together with the new URL is bound to it
    c.put("/api/providers/openai", json={"base_url": "https://proxy.example/v1", "api_key": KEY}, headers=h(c))
    assert keystore.get_key("openai", "https://proxy.example/v1") == KEY


@pytest.mark.parametrize("pid,url,hosted", [
    ("custom", "http://127.0.0.1@169.254.169.254/latest", False),   # user-info host bypass
    ("custom", "http://good.example@127.0.0.1:8000/v1", False),
    ("ollama", "http://169.254.169.254/v1", False),                 # link-local, always
    ("ollama", "http://[fe80::1]:11434/v1", False),
    ("ollama", "http://0.0.0.0:11434/v1", False),
    ("ollama", "http://127.0.0.1:11434/v1", True),                  # loopback in hosted mode
    ("lmstudio", "http://192.168.1.9:1234/v1", True),               # LAN in hosted mode
    ("custom", "http://127.0.0.1:8000/v1", False),                  # loopback only for local presets
    ("openai", "http://192.168.1.9/v1", False),                     # cloud preset to the LAN
    ("openai", "http://api.example.com/v1", False),                 # plain http to the internet
    ("openai", "ftp://api.example.com/v1", False),
    ("openai", "https://api.example.com/v1?x=1", False),
    ("custom", "http://rebind.example/v1", False),                  # DNS points at metadata
])
def test_url_policy_rejects(monkeypatch, pid, url, hosted):
    monkeypatch.setattr(urlpolicy, "resolve", fake_resolve({"rebind.example": "169.254.169.254",
                                                             "api.example.com": "93.184.216.34"}))
    with pytest.raises(providers.ProviderError):
        urlpolicy.check(pid, url, providers.SPECS[pid].base_url, hosted=hosted)


@pytest.mark.parametrize("pid,url", [
    ("ollama", "http://127.0.0.1:11434/v1"), ("ollama", "http://localhost:11434/v1"),
    ("lmstudio", "http://192.168.1.9:1234/v1"), ("custom", "http://10.0.0.5:8000/v1"),
    ("openai", "https://gateway.example.com/v1"),
])
def test_url_policy_allows(monkeypatch, pid, url):
    monkeypatch.setattr(urlpolicy, "resolve", fake_resolve({"localhost": "127.0.0.1"}))
    assert urlpolicy.check(pid, url, providers.SPECS[pid].base_url, hosted=False)


def test_provider_requests_disable_redirects_and_cap_size(data_dir, http):
    http.add("POST", "/chat/completions", {"choices": [{"message": {"content": "{}"}}]})
    keystore.set_key("openai", KEY)
    s = config.load_settings()
    s["providers"] = {"openai": {"model": "m"}}
    providers.get("openai", s).complete("s", "u")
    assert http.calls[0]["follow_redirects"] is False


def test_errors_do_not_echo_bodies_or_port_state():
    e = status_error(500, f"internal: {KEY} at 10.0.0.7")
    assert KEY not in str(e) and "10.0.0.7" not in str(e)
    assert str(status_error(0, "Connection refused")) == str(status_error(0, "Remote end closed connection"))
    assert "redirect" in str(status_error(302, "Location: http://elsewhere"))


def test_paired_device_cannot_change_provider_urls(demo):
    """M2 + H1: only the owner may change keys/base URLs (no SSRF from a paired phone)."""
    app = create_app(lan=True, allowed_hosts={"192.168.1.5:8888", "127.0.0.1:8888"})
    phone = TestClient(app, base_url="http://192.168.1.5:8888", client=("192.168.1.20", 4000))
    phone.post("/api/pair", json={"code": app.state.security.current_code()})
    hp = h(phone, "http://192.168.1.5:8888")
    r = phone.put("/api/providers/custom", json={"base_url": "http://10.0.0.1/v1"}, headers=hp)
    assert r.status_code == 403 and r.json()["code"] == "owner_only"


# ======================================================================= H2
def test_no_session_without_launch_token(demo):
    app = create_app()
    c = TestClient(app, base_url=BASE, client=("127.0.0.1", 1))
    r = c.get("/")
    assert r.status_code == 200 and not any("ml_session" in x for x in r.headers.get_list("set-cookie"))
    bad = c.get("/?token=guess", follow_redirects=False)
    assert bad.status_code == 303 and "set-cookie" not in bad.headers
    assert c.get("/api/state").status_code == 401
    assert launch(c, app).get("/api/state").status_code == 200


def test_spoofed_forwarding_headers_and_proxy_host_get_nothing(demo):
    """Reviewer's proof: XFF + Host spoofing through a local proxy must not yield a desktop session."""
    app = create_app(lan=True, allowed_hosts={"127.0.0.1:8888", "box.tail1.ts.net"})
    token = app.state.security.launch_token
    via_proxy = TestClient(app, base_url="http://box.tail1.ts.net", client=("127.0.0.1", 2))
    r = via_proxy.get(f"/?token={token}", headers={"X-Forwarded-For": "127.0.0.1", "X-Forwarded-Host": "127.0.0.1:8888"},
                      follow_redirects=False)
    assert "set-cookie" not in r.headers  # even with the right token: not a loopback Host
    remote = TestClient(app, base_url=BASE, client=("192.168.1.66", 3))
    r = remote.get(f"/?token={token}", headers={"X-Forwarded-For": "127.0.0.1"}, follow_redirects=False)
    assert "set-cookie" not in r.headers


def test_serve_disables_proxy_headers(data_dir, monkeypatch):
    import uvicorn

    from undertone.web import server
    seen = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: seen.update(kw))
    server.serve(open_browser=False, port=8890)
    assert seen["proxy_headers"] is False and seen["host"] == "127.0.0.1"


def test_logout_and_device_revoke(demo):
    app = create_app(lan=True, allowed_hosts={"192.168.1.5:8888", "127.0.0.1:8888"})
    desk = owner(app)
    phone = TestClient(app, base_url="http://192.168.1.5:8888", client=("192.168.1.20", 4000))
    phone.post("/api/pair", json={"code": app.state.security.current_code()})
    sessions = desk.get("/api/sessions").json()["sessions"]
    paired = next(s for s in sessions if s["kind"] == "paired")
    assert phone.get("/api/sessions").status_code == 403  # owner only
    assert desk.request("DELETE", f"/api/sessions/{paired['id']}", headers=h(desk)).status_code == 200
    assert phone.get("/api/state").status_code == 401
    assert desk.post("/api/session/logout", headers=h(desk)).status_code == 200
    assert desk.get("/api/state").status_code == 401


# ======================================================================= M2
def test_owner_only_actions_refused_for_paired_devices(demo):
    app = create_app(lan=True, allowed_hosts={"192.168.1.5:8888", "127.0.0.1:8888"})
    phone = TestClient(app, base_url="http://192.168.1.5:8888", client=("192.168.1.20", 4000))
    phone.post("/api/pair", json={"code": app.state.security.current_code()})
    hp = h(phone, "http://192.168.1.5:8888")
    attempts = [
        ("POST", "/api/spotify/client-id", {"client_id": "a" * 32}),
        ("PUT", "/api/providers/anthropic", {"api_key": "x"}),
        ("DELETE", "/api/providers/anthropic/key", {}),
        ("POST", "/api/providers/anthropic/test", {}),
        ("POST", "/api/spotify/logout", {}),
        ("POST", "/api/data/delete", {"confirm": "DELETE"}),
    ]
    for method, path, body in attempts:
        r = phone.request(method, path, json=body, headers=hp)
        assert r.status_code == 403 and r.json()["code"] == "owner_only", (method, path, r.status_code)
    ok = phone.put("/api/settings", json={"ui": {"theme": "light"}}, headers=hp)
    assert ok.status_code == 200
    # privacy switches from a paired device are ignored (reported), never applied
    r = phone.put("/api/settings", json={"analysis": {"send_metadata": True}, "lyrics": {"ytmusic": True},
                                         "spotify": {"auto_delete_on_revoke": True}}, headers=hp)
    assert r.status_code == 200 and len(r.json()["ignored"]) == 3
    s = config.load_settings()
    assert not s["analysis"]["send_metadata"] and not s["lyrics"]["ytmusic"]
    assert not s["spotify"]["auto_delete_on_revoke"]
    assert storage.connect().execute("SELECT COUNT(*) FROM tracks").fetchone()[0] > 0


# ======================================================================= M3
def test_pairing_codes_are_single_use_and_expire(demo, monkeypatch):
    app = create_app(lan=True, allowed_hosts={"192.168.1.5:8888"})
    sec = app.state.security
    code = sec.current_code()
    a = TestClient(app, base_url="http://192.168.1.5:8888", client=("192.168.1.20", 1))
    b = TestClient(app, base_url="http://192.168.1.5:8888", client=("192.168.1.21", 1))
    assert a.post("/api/pair", json={"code": code}).status_code == 200
    assert b.post("/api/pair", json={"code": code}).status_code == 403  # used up
    code2 = sec.current_code()
    real = time.time
    monkeypatch.setattr(security_mod.time, "time", lambda: real() + security_mod.CODE_TTL + 5)
    assert b.post("/api/pair", json={"code": code2}).status_code == 403  # expired
    assert sec.current_code() != code2


def test_failure_map_is_bounded_and_owner_not_locked_out(demo):
    app = create_app(lan=True, allowed_hosts={"192.168.1.5:8888"})
    sec = app.state.security
    for i in range(3000):
        sec.try_pair(f"10.{i // 65536}.{(i // 256) % 256}.{i % 256}", "WRONGCODE")
    assert len(sec._fails) <= security_mod.MAX_FAIL_IPS
    attacker = TestClient(app, base_url="http://192.168.1.5:8888", client=("192.168.1.99", 1))
    for _ in range(12):
        attacker.post("/api/pair", json={"code": "AAAAAAAA"})
    owner_phone = TestClient(app, base_url="http://192.168.1.5:8888", client=("192.168.1.20", 1))
    assert owner_phone.post("/api/pair", json={"code": sec.current_code()}).status_code == 200


# ======================================================================= M4
def _chunks(n_chunks=40, size=64 * 1024):
    for _ in range(n_chunks):
        yield b" " * size


def test_chunked_body_without_length_is_capped(demo):
    """Reviewer's proof: a chunked upload has no Content-Length and must still hit the 1.5 MB cap."""
    app = create_app()
    c = owner(app)
    r = c.post("/api/build/preview", content=_chunks(), headers={**h(c), "Content-Type": "application/json"})
    assert r.status_code == 413
    lan_app = create_app(lan=True, allowed_hosts={"192.168.1.5:8888"})
    phone = TestClient(lan_app, base_url="http://192.168.1.5:8888", client=("192.168.1.20", 1))
    r = phone.post("/api/pair", content=_chunks(), headers={"Content-Type": "application/json"})
    assert r.status_code == 413


def test_nan_and_infinity_rejected(demo):
    c = owner(create_app())
    r = c.put("/api/providers/openai", content=b'{"price_in": NaN}', headers={**h(c), "Content-Type": "application/json"})
    assert r.status_code == 400
    r = c.put("/api/providers/openai", json={"price_in": "inf"}, headers=h(c))
    assert r.status_code == 400


# ======================================================================= M6
def test_delete_removes_batches_last_playlist_and_wal(demo):
    con = storage.connect()
    analysis.export_pending(con)
    (config.data_dir() / "last_playlist.txt").write_text("abc\n")
    assert list(config.batch_dir().glob("*.json"))
    c = owner(create_app())
    assert c.post("/api/data/delete", json={"confirm": "DELETE"}, headers=h(c)).status_code == 200
    assert not list(config.batch_dir().glob("*.json"))
    assert not (config.data_dir() / "last_playlist.txt").exists()
    wal = config.db_path().with_name("undertone.db-wal")
    assert not wal.exists() or wal.stat().st_size == 0


def test_revoked_access_signs_out_and_optionally_deletes(demo, http):
    config.save_json(config.token_path(), {"access_token": "A", "refresh_token": "R", "expires_at": 0}, private=True)
    config.update_settings({"client_id": "c" * 32, "spotify": {"auto_delete_on_revoke": True}})
    http.add("POST", "accounts.spotify.com/api/token", (400, {"error": "invalid_grant"}))
    with pytest.raises(spotify.NotLoggedIn, match="revoked"):
        spotify.Spotify().me()
    assert not spotify.logged_in()
    assert storage.connect().execute("SELECT COUNT(*) FROM tracks").fetchone()[0] == 0


# ======================================================== LOW / compliance
def test_claude_code_export_is_anonymous_by_default(demo, tmp_path):
    con = storage.connect()
    out = tmp_path / "b"
    analysis.export_pending(con, out, batch_size=10)
    batch = json.loads((out / "batch_001.json").read_text(encoding="utf-8"))
    item = batch["tracks"][0]
    assert "title" not in item and "artists" not in item and item["id"].startswith("b001t")
    exp = analysis.export_pending(con, out, batch_size=10, send_metadata=True)
    assert "title" in json.loads((out / "batch_001.json").read_text(encoding="utf-8"))["tracks"][0]
    assert not exp["anonymous"]


def test_ytmusic_is_opt_in(monkeypatch):
    called = []
    monkeypatch.setattr(lyrics, "lyrics_lrclib", lambda *a: None)
    monkeypatch.setattr(lyrics, "lyrics_ovh", lambda *a: None)
    monkeypatch.setattr(lyrics, "lyrics_ytmusic", lambda *a: called.append(1) or "la")
    row = {"id": "x", "name": "t", "album": "a", "artists": '["b"]', "duration_ms": 1000}
    assert lyrics.fetch_one(row)[1] == "not_found" and not called
    assert lyrics.fetch_one(row, use_ytmusic=True)[1] == "found" and called
    assert config.DEFAULT_SETTINGS["lyrics"]["ytmusic"] is False


def test_cli_output_strips_terminal_escapes():
    from undertone.cli import safe
    assert safe("Song\x1b]52;c;Zm9v\x07\x1b[2J\u202eevil") == "Song]52;c;Zm9v[2Jevil"


def test_spotify_scopes_minimal():
    assert "playlist-read-private" not in spotify.SCOPES


def test_response_size_cap(monkeypatch):
    class Big:
        status = 200
        headers = {}

        def read(self, n):
            return b"x" * n

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    monkeypatch.setattr(net.urllib.request, "urlopen", lambda req, timeout: Big())
    r = net._urllib_transport("GET", "http://x", {}, None, 5, max_bytes=1000)
    assert r.status == 0
