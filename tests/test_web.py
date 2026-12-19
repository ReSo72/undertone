import base64
import json

import pytest
from starlette.testclient import TestClient

from undertone import config, keystore, spotify, storage
from undertone.web.app import create_app

BASE = "http://127.0.0.1:8888"


def launch(c, app):
    """Open the launch link that `undertone web` prints (the only way the desktop gets a session)."""
    r = c.get(f"/?token={app.state.security.launch_token}", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/"
    return c


def local_client(**kw):
    app = create_app(**kw)
    c = TestClient(app, base_url=BASE, client=("127.0.0.1", 50000))
    return launch(c, app)


def csrf(c):
    return {"X-CSRF-Token": c.cookies.get("ml_csrf"), "Origin": BASE}


@pytest.fixture
def client(demo):
    return local_client()


def test_security_headers_and_index(client):
    r = client.get("/")
    assert r.status_code == 200
    csp = r.headers["content-security-policy"]
    assert "default-src 'self'" in csp and "script-src 'self'" in csp and "unsafe-inline" not in csp
    assert r.headers["x-frame-options"] == "DENY" and r.headers["referrer-policy"] == "no-referrer"
    api = client.get("/api/state")
    assert api.headers["cache-control"] == "no-store"


def test_host_header_allowlist_blocks_rebinding(demo):
    app = create_app()
    c = TestClient(app, base_url="http://evil.example:8888", client=("127.0.0.1", 1))
    assert c.get("/").status_code == 421
    assert c.get("/api/state").status_code == 421


def test_api_requires_session(demo):
    c = TestClient(create_app(), base_url=BASE, client=("127.0.0.1", 50000))
    r = c.get("/api/state")
    assert r.status_code == 401 and r.json()["code"] == "auth"
    assert c.get("/api/session").json()["authenticated"] is False


def test_remote_client_gets_no_auto_session(demo):
    c = TestClient(create_app(lan=True, allowed_hosts={"192.168.1.5:8888"}), base_url="http://192.168.1.5:8888",
                   client=("192.168.1.20", 4000))
    r = c.get("/")
    assert "ml_session" not in r.cookies
    assert c.get("/api/library").status_code == 401


def test_csrf_and_origin(client):
    body = {"ui": {"theme": "light"}}
    assert client.put("/api/settings", json=body).status_code == 403
    assert client.put("/api/settings", json=body, headers={"X-CSRF-Token": "wrong", "Origin": BASE}).status_code == 403
    bad_origin = {"X-CSRF-Token": client.cookies.get("ml_csrf"), "Origin": "http://evil.example"}
    assert client.put("/api/settings", json=body, headers=bad_origin).status_code == 403
    r = client.put("/api/settings", json=body, headers=csrf(client))
    assert r.status_code == 200 and r.json()["settings"]["ui"]["theme"] == "light"


def test_lan_pairing_flow(demo):
    app = create_app(lan=True, allowed_hosts={"192.168.1.5:8888", "127.0.0.1:8888"}, lan_url="http://192.168.1.5:8888")
    code = app.state.security.pair_code
    phone = TestClient(app, base_url="http://192.168.1.5:8888", client=("192.168.1.20", 4000))
    origin = {"Origin": "http://192.168.1.5:8888"}
    assert phone.post("/api/pair", json={"code": "WRONG123"}, headers=origin).status_code == 403
    assert phone.post("/api/pair", json={"code": code}, headers={"Origin": "http://evil"}).status_code == 403
    r = phone.post("/api/pair", json={"code": f"{code[:4]}-{code[4:].lower()}"}, headers=origin)
    assert r.status_code == 200
    assert phone.get("/api/state").status_code == 200
    # QR/LAN info is desktop-only
    assert phone.get("/api/lan").status_code == 403
    assert phone.get("/api/lan/qr.svg").status_code == 404
    # Spotify sign-in must happen on the desktop (redirect URI is 127.0.0.1)
    r = phone.post("/api/spotify/login", headers={"X-CSRF-Token": phone.cookies.get("ml_csrf"), **origin})
    assert r.status_code == 403 and r.json()["code"] == "local_only"
    desk = TestClient(app, base_url=BASE, client=("127.0.0.1", 5))
    launch(desk, app)
    info = desk.get("/api/lan").json()
    assert info["code"] != code and info["devices"] == 1  # codes are single-use
    qr = desk.get("/api/lan/qr.svg")
    assert qr.status_code == 200 and qr.text.lstrip().startswith("<svg")


def test_pairing_rate_limit(demo):
    app = create_app(lan=True, allowed_hosts={"192.168.1.5:8888"})
    phone = TestClient(app, base_url="http://192.168.1.5:8888", client=("192.168.1.66", 4000))
    codes = [phone.post("/api/pair", json={"code": "AAAAAAAA"}).status_code for _ in range(11)]
    assert codes[:10] == [403] * 10 and codes[10] == 429
    good = phone.post("/api/pair", json={"code": app.state.security.pair_code})
    assert good.status_code == 429  # still locked out


def test_library_facets_detail_override(client):
    lib = client.get("/api/library?lang=ar&mood=sadness>=1&limit=5").json()
    assert lib["total"] >= 1 and len(lib["items"]) <= 5
    assert all("lyrics" not in it for it in lib["items"])
    assert client.get("/api/library?mood=bogus>=1").status_code == 400
    facets = client.get("/api/facets").json()
    assert facets["languages"]
    tid = lib["items"][0]["id"]
    d = client.get(f"/api/tracks/{tid}").json()
    assert d["lyrics"] is None or isinstance(d["lyrics"], str)
    assert client.get("/api/tracks/doesNotExist000").status_code == 404
    assert client.get("/api/tracks/bad..id").status_code == 400
    r = client.put(f"/api/tracks/{tid}/analysis", json={"moods": {"calm": 3, "evil": 9}, "energy": 9, "themes": ["mine"]},
                   headers=csrf(client))
    assert r.status_code == 200
    d = r.json()
    assert d["moods"]["calm"] == 3 and d["energy"] == 5 and d["edited"] and "evil" not in d["moods"]


def test_build_preview(client):
    r = client.post("/api/build/preview", json={"prompt": "arabic and english songs about missing home, 8 songs"},
                    headers=csrf(client))
    data = r.json()
    assert r.status_code == 200 and len(data["tracks"]) == 8 and data["intent"]["languages"] == ["ar", "en"]
    assert data["colors"]


def test_refine_requires_provider(client):
    r = client.post("/api/build/refine", json={"prompt": "sad"}, headers=csrf(client))
    assert r.status_code == 502 and r.json()["code"] == "provider"


def test_providers_never_expose_keys(client):
    secret = "sk-ant-VERYSECRET-999"
    r = client.put("/api/providers/anthropic", json={"api_key": secret, "model": "claude-haiku-5-5", "activate": True},
                   headers=csrf(client))
    assert r.status_code == 200 and secret not in r.text
    assert keystore.get_key("anthropic") == secret
    for path in ("/api/providers", "/api/state"):
        assert secret not in client.get(path).text
    assert client.get("/api/state").json()["provider_ready"] is True
    bad = client.put("/api/providers/openai", json={"base_url": "http://evil.example/v1"}, headers=csrf(client))
    assert bad.status_code == 400
    ok = client.put("/api/providers/ollama", json={"base_url": "http://192.168.1.9:11434/v1"}, headers=csrf(client))
    assert ok.status_code == 200
    assert client.delete("/api/providers/anthropic/key", headers=csrf(client)).status_code == 200
    assert not keystore.has_key("anthropic")


def test_estimate_and_jobs_validation(client):
    est = client.post("/api/analysis/estimate", json={}, headers=csrf(client)).json()
    assert est["tracks"] >= 0 and "input_tokens" in est
    assert client.post("/api/jobs", json={"kind": "nope"}, headers=csrf(client)).status_code == 400
    r = client.post("/api/jobs", json={"kind": "sync"}, headers=csrf(client))
    assert r.status_code == 409 and r.json()["code"] == "spotify_auth"
    r = client.post("/api/jobs", json={"kind": "analysis"}, headers=csrf(client))
    assert r.status_code == 502  # no key configured


def test_create_playlist_validates_and_records(client, monkeypatch):
    seen = {}

    def fake_create(name, ids, description="", public=False, cover_jpeg_b64=None, sp=None):
        seen.update(name=name, ids=ids, cover=cover_jpeg_b64)
        return {"playlist_id": "PL", "url": "https://open.spotify.com/playlist/PL", "tracks_added": len(ids),
                "public": False, "cover_set": True}
    monkeypatch.setattr(spotify, "create_playlist", fake_create)
    monkeypatch.setattr(spotify, "logged_in", lambda: True)
    h = csrf(client)
    assert client.post("/api/playlists", json={"name": "", "track_ids": ["a" * 22]}, headers=h).status_code == 400
    assert client.post("/api/playlists", json={"name": "x", "track_ids": []}, headers=h).status_code == 400
    png = base64.b64encode(b"\x89PNG....").decode()
    assert client.post("/api/playlists", json={"name": "x", "track_ids": ["a" * 22], "cover_jpeg": png}, headers=h).status_code == 400
    jpeg = base64.b64encode(b"\xff\xd8\xff\xe0jpeg").decode()
    r = client.post("/api/playlists", json={"name": "Rain", "track_ids": ["a" * 22, "../etc", "b" * 22],
                                            "cover_jpeg": "data:image/jpeg;base64," + jpeg, "colors": ["sadness", "x"]}, headers=h)
    assert r.status_code == 200 and seen["ids"] == ["a" * 22, "b" * 22] and seen["cover"] == jpeg
    hist = client.get("/api/playlists").json()["playlists"]
    assert hist[0]["name"] == "Rain" and hist[0]["colors"] == ["sadness"]
    assert client.request("DELETE", f"/api/playlists/{hist[0]['id']}", json={}, headers=h).json()["ok"]


def test_oauth_callback_state_checks(client, http):
    config.update_settings({"client_id": "a" * 32})
    assert client.get("/callback?code=x&state=forged").status_code == 400
    login = client.post("/api/spotify/login", headers=csrf(client)).json()
    state = login["url"].split("state=")[1].split("&")[0]
    http.add("POST", "accounts.spotify.com/api/token", {"access_token": "AT", "refresh_token": "RT", "expires_in": 3600,
                                                         "scope": "ugc-image-upload"})
    http.add("GET", "api.spotify.com/v1/me", {"id": "u", "display_name": "Demo <b>User</b>"})
    r = client.get(f"/callback?code=abc&state={state}")
    assert r.status_code == 200 and "Demo &lt;b&gt;User&lt;/b&gt;" in r.text
    assert spotify.logged_in()
    assert client.get(f"/callback?code=abc&state={state}").status_code == 400  # single use


def test_client_id_and_delete_data(client):
    h = csrf(client)
    assert client.post("/api/spotify/client-id", json={"client_id": "nope"}, headers=h).status_code == 400
    assert client.post("/api/spotify/client-id", json={"client_id": "ab" * 16}, headers=h).status_code == 200
    assert client.post("/api/data/delete", json={}, headers=h).status_code == 400
    assert client.post("/api/data/delete", json={"confirm": "DELETE"}, headers=h).status_code == 200
    con = storage.connect()
    assert con.execute("SELECT COUNT(*) FROM tracks").fetchone()[0] == 0


def test_body_size_limit(client):
    r = client.post("/api/build/preview", content=b"x" * 2_000_000,
                    headers={**csrf(client), "Content-Type": "application/json"})
    assert r.status_code == 413


def test_static_assets_served(client):
    for p in ("/static/js/app.js", "/static/css/app.css", "/sw.js", "/manifest.webmanifest", "/static/icons/icon-192.png"):
        assert client.get(p).status_code == 200, p
    man = json.loads(client.get("/manifest.webmanifest").text)
    assert any(i.get("purpose") == "maskable" for i in man["icons"])


def test_reverse_proxy_from_loopback_must_still_pair(demo):
    """tailscale serve / nginx on this machine forward remote users from 127.0.0.1 with their own Host."""
    app = create_app(lan=True, allowed_hosts={"127.0.0.1:8888", "localhost:8888", "box.tail1234.ts.net"})
    proxied = TestClient(app, base_url="http://box.tail1234.ts.net", client=("127.0.0.1", 9))
    r = proxied.get("/")
    assert "ml_session" not in r.cookies
    assert proxied.get("/api/state").status_code == 401
    assert proxied.get("/api/lan").status_code == 401
    code = app.state.security.pair_code
    assert proxied.post("/api/pair", json={"code": code}, headers={"Origin": "https://box.tail1234.ts.net"}).status_code == 200
    assert proxied.get("/api/state").json()["local"] is False
