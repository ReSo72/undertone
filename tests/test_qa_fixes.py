"""Regression tests for the QA round."""
import json
import time

import pytest
from starlette.testclient import TestClient

from undertone import analysis, builder, cli, config, jobs, keystore, lyrics, storage
from undertone.providers.base import Completion, Provider, ProviderSpec
from undertone.web import hosted
from undertone.web.app import create_app


def owner_client(app, base="http://127.0.0.1:8888"):
    c = TestClient(app, base_url=base, client=("127.0.0.1", 1))
    c.get(f"/?token={app.state.security.launch_token}", follow_redirects=False)
    return c


def h(c, origin="http://127.0.0.1:8888"):
    return {"X-CSRF-Token": c.cookies.get("ml_csrf"), "Origin": origin}


# ------------------------------------------------- HIGH 1: database is locked
def test_lyrics_job_does_not_lock_the_database(demo, monkeypatch):
    con = storage.connect()
    con.execute("DELETE FROM lyrics")  # everything needs lyrics again
    con.commit()
    con.close()
    monkeypatch.setattr(lyrics, "fetch_one", lambda row, use_yt=False: (row["id"], "found", "test", "la la", 0))
    mgr = jobs.JobManager()
    t0 = time.time()
    job = mgr.start("lyrics", {"workers": 2})
    mgr.wait(job["id"], timeout=25)
    final = mgr.get(job["id"])
    assert final["status"] == "done", final.get("error")
    assert time.time() - t0 < 15  # previously stalled on the 30 s busy timeout around song 16
    assert final["progress"] == final["total"] == 120


# --------------------------------------------- HIGH 2: redirect URI follows the port
def test_redirect_uri_follows_the_port(demo):
    config.update_settings({"client_id": "a" * 32})
    app = create_app(port=9123)
    c = owner_client(app, "http://127.0.0.1:9123")
    assert c.get("/api/state").json()["redirect_uri"] == "http://127.0.0.1:9123/callback"
    r = c.post("/api/spotify/login", headers=h(c, "http://127.0.0.1:9123"))
    assert "redirect_uri=http%3A%2F%2F127.0.0.1%3A9123%2Fcallback" in r.json()["url"]


# ---------------------------------------------------- MED 1: odd prompts / errors
@pytest.mark.parametrize("prompt", [":", ";", "...", "،", "   "])
def test_punctuation_prompts_do_not_crash(demo, prompt):
    c = owner_client(create_app())
    r = c.post("/api/build/preview", json={"prompt": prompt}, headers=h(c))
    assert r.status_code == 200 and r.json()["name"] == "Undertone mix"


def test_cli_has_no_tracebacks(demo, capsys):
    with pytest.raises(SystemExit) as e:
        cli.main(["setup", "--client-id", "not-a-client-id"])
    assert e.value.code == 1 and "32 hexadecimal" in capsys.readouterr().err
    cli.main(["build", ":", "--format", "json"])
    assert json.loads(capsys.readouterr().out)["name"] == "Undertone mix"


def test_unexpected_errors_are_generic_500(demo, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("secret internals")
    monkeypatch.setattr(builder, "preview", boom)
    c = owner_client(create_app())
    r = c.post("/api/build/preview", json={"prompt": "sad"}, headers=h(c))
    assert r.status_code == 500 and "secret internals" not in r.text and r.json()["code"] == "internal"


def test_unknown_provider_is_404(demo):
    c = owner_client(create_app())
    for method, path in (("PUT", "/api/providers/nope"), ("DELETE", "/api/providers/nope/key"),
                         ("POST", "/api/providers/nope/test"), ("GET", "/api/providers/nope/models")):
        r = c.request(method, path, json={} if method != "GET" else None, headers=h(c))
        assert r.status_code == 404, (method, path, r.status_code)


# ----------------------------------------------------- MED 4: keychain namespace
def test_keychain_namespaced_per_data_dir(tmp_path, monkeypatch):
    store = {}

    class FakeKeyring:
        @staticmethod
        def get_password(service, user):
            return store.get((service, user))

        @staticmethod
        def set_password(service, user, value):
            store[(service, user)] = value

        @staticmethod
        def delete_password(service, user):
            store.pop((service, user), None)
    monkeypatch.setitem(keystore._keyring_state, "mod", FakeKeyring)
    monkeypatch.setenv("UNDERTONE_DATA", str(tmp_path / "one"))
    keystore.set_key("openai", "sk-one")
    monkeypatch.setenv("UNDERTONE_DATA", str(tmp_path / "two"))
    assert keystore.get_key("openai") is None
    keystore.set_key("openai", "sk-two")
    monkeypatch.setenv("UNDERTONE_DATA", str(tmp_path / "one"))
    assert keystore.get_key("openai") == "sk-one"
    assert len({svc for svc, _ in store}) == 2


# ------------------------------------------------------- LOW: prompt numbers
@pytest.mark.parametrize("prompt,size,name", [
    ("90s hip hop", 30, "90s hip hop"),
    ("songs from 2010", 30, "From 2010"),
    ("2pac", 30, "2pac"),
    ("top 100 love songs", 30, "Top 100 love songs"),
    ("sad songs, 25 songs", 25, "Sad songs"),
    ("~20 calm", 20, "Calm"),
    ("gym hype 30-40 songs", 35, "Gym hype"),
    ("٢٠ أغنية حزينة", 20, "حزينة"),
    ("40", 40, "Undertone mix"),
])
def test_prompt_numbers(prompt, size, name):
    it = builder.parse_request(prompt)
    assert it["size"] == size and builder.suggest_name(it) == name


# --------------------------------------------- LOW: failing songs aren't retried forever
class AlwaysBroken(Provider):
    def __init__(self):
        super().__init__(ProviderSpec("fake", "Fake", "fake", needs_key=False, default_model="m"), {}, None,
                         sleep=lambda s: None)
        self.calls = 0

    def _complete(self, system, user, *, schema, max_tokens):
        self.calls += 1
        return Completion("not json at all", 1, 1)

    def price(self):
        return None


def test_failing_songs_give_up_after_three_attempts(data_dir):
    con = storage.connect()
    storage.upsert_track(con, {"id": "a" * 22, "name": "x", "artists": [{"name": "y"}]}, "2026-01-01")
    storage.save_lyrics(con, "a" * 22, "found", "t", "la la")
    con.commit()
    settings = {"analysis": {"batch_size": 5, "concurrency": 1, "max_chars": 100, "send_metadata": False}}
    for _ in range(analysis.MAX_ATTEMPTS):
        analysis.run(con, AlwaysBroken(), settings)
    assert analysis.pending_rows(con) == []
    assert storage.counts(con)["analysis_gave_up"] == 1
    p = AlwaysBroken()
    analysis.run(con, p, settings)
    assert p.calls == 0  # skipped now
    analysis.run(con, p, settings, retry_failed=True)
    assert p.calls == 1


def test_estimate_shows_a_range(demo):
    from undertone import providers
    est = analysis.estimate(storage.connect(), providers.get("anthropic"))
    assert est["cost_usd_high"] > est["cost_usd"] > 0


# ------------------------------------------------------------- LOW: misc
def test_hosted_check_rejects_userinfo():
    cfg = hosted.merged({"base_url": "https://me@music.example.com", "cf_team": "t", "cf_aud": "a" * 64,
                         "allowed_emails": ["me@example.com"]})
    assert any("user name" in p for p in hosted.validate(cfg))


def test_set_lyrics_keeps_edited_analysis(demo, tmp_path, capsys):
    con = storage.connect()
    tid = con.execute("SELECT track_id FROM analysis LIMIT 1").fetchone()[0]
    analysis.apply_override(con, tid, {"moods": {"calm": 3}})
    f = tmp_path / "l.txt"
    f.write_text("new words", encoding="utf-8")
    cli.main(["set-lyrics", tid, "--file", str(f)])
    assert "edited analysis was kept" in capsys.readouterr().out
    assert storage.connect().execute("SELECT edited FROM analysis WHERE track_id=?", (tid,)).fetchone()[0] == 1


def test_import_reports_skipped_edited(demo, tmp_path):
    con = storage.connect()
    tid = con.execute("SELECT track_id FROM analysis LIMIT 1").fetchone()[0]
    analysis.apply_override(con, tid, {"moods": {"calm": 3}})
    out = tmp_path / "b"
    out.mkdir()
    (out / "result_001.json").write_text(json.dumps({"tracks": [{"id": tid, "moods": {"party": 3}}]}), encoding="utf-8")
    r = analysis.import_results(con, [out])
    assert r["imported"] == 0 and r["skipped_edited"] == 1


# -------------------------------------------------- designer follow-ups (backend)
def test_state_exposes_auto_delete_setting(demo):
    c = owner_client(create_app())
    assert c.get("/api/state").json()["settings"]["spotify"] == {"auto_delete_on_revoke": False}


def test_facets_count_every_language(data_dir):
    from undertone import catalog
    con = storage.connect()
    for i, langs in enumerate((["ar", "en"], ["en"], ["ar"])):
        tid = f"{i}" * 22
        storage.upsert_track(con, {"id": tid, "name": f"song {i}", "artists": [{"name": "y"}]}, "2026-01-01")
        analysis.store(con, analysis.validate_analysis({"id": tid, "languages": langs, "moods": {}}))
    con.commit()
    counts = dict(catalog.facets(con)["languages"])
    assert counts == {"ar": 2, "en": 2}
    assert catalog.query(con, langs=["en"])[1] == counts["en"]


def test_every_error_has_a_stable_code(demo):
    app = create_app()
    c = owner_client(app)
    hd = h(c)
    cases = [
        c.post("/api/pair", json={"code": "x"}, headers=hd),                       # not LAN
        c.post("/api/build/preview", content=b"{bad", headers={**hd, "Content-Type": "application/json"}),
        c.post("/api/build/preview", content=b"x" * 2_000_000, headers={**hd, "Content-Type": "application/json"}),
        c.get("/api/tracks/doesNotExist000"),
        c.get("/api/lan/qr.svg"),
        TestClient(app, base_url="http://evil.example:8888").get("/api/state"),
        TestClient(app, base_url="http://127.0.0.1:8888").get("/api/state"),        # no session
        c.post("/api/spotify/client-id", json={"client_id": "x"}, headers=hd),
    ]
    for r in cases:
        body = r.json()
        assert body.get("code") and body["code"] != "error", (r.status_code, body)
    assert [r.json()["code"] for r in cases[:3]] == ["not_lan", "bad_json", "too_large"]


def test_static_urls_are_versioned_and_cached(demo):
    app = create_app()
    c = owner_client(app)
    v = app.state.static_version
    html = c.get("/")
    assert html.headers["cache-control"] == "no-cache"
    assert f'/static/v/{v}/js/app.js"' in html.text and f'/static/v/{v}/css/app.css"' in html.text
    assert "immutable" in c.get(f"/static/v/{v}/js/views/welcome.js").headers["cache-control"]
    old = c.get("/static/v/oldbuild/js/views/welcome.js"); assert old.status_code == 200 and old.headers["cache-control"] == "no-cache"
    assert c.get(f"/static/v/{v}/../app.py").status_code == 404
    assert "immutable" in c.get(f"/static/js/app.js?v={v}").headers["cache-control"]
    assert c.get("/static/js/api.js").headers["cache-control"] == "no-cache"  # module imports revalidate
    assert c.get("/static/js/app.js?v=old").headers["cache-control"] == "no-cache"


def test_sessions_are_capped_per_kind(demo):
    from undertone.web.security import MAX_SESSIONS
    app = create_app()
    sec = app.state.security
    for _ in range(40):
        sec.create_session("local", "127.0.0.1")
    assert sum(1 for s in sec._sessions.values() if s["kind"] == "local") == MAX_SESSIONS["local"]
    on_disk = json.loads((config.data_dir() / "sessions.json").read_text())
    assert len(on_disk) == MAX_SESSIONS["local"]


def test_paired_settings_save_ignores_owner_only_keys(demo):
    app = create_app(lan=True, allowed_hosts={"192.168.1.5:8888", "127.0.0.1:8888"})
    phone = TestClient(app, base_url="http://192.168.1.5:8888", client=("192.168.1.20", 1))
    phone.post("/api/pair", json={"code": app.state.security.current_code()})
    r = phone.put("/api/settings", json={"ui": {"theme": "light"}, "analysis": {"send_metadata": True, "batch_size": 7},
                                         "lyrics": {"ytmusic": True}, "spotify": {"auto_delete_on_revoke": True}},
                  headers=h(phone, "http://192.168.1.5:8888"))
    assert r.status_code == 200
    out = r.json()
    assert sorted(out["ignored"]) == ["analysis.send_metadata", "lyrics.ytmusic", "spotify.auto_delete_on_revoke"]
    s = config.load_settings()
    assert s["ui"]["theme"] == "light" and s["analysis"]["batch_size"] == 7
    assert s["analysis"]["send_metadata"] is False and s["lyrics"]["ytmusic"] is False
