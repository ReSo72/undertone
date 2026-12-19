"""Regression tests for the 1.1 QA + security review. Each one asserts the fixed behaviour."""
import hashlib
import json
import sqlite3
import sys
import time
import urllib.parse

import pytest
from starlette.testclient import TestClient

from undertone import catalog, cli, config, keystore, match, sources, storage
from undertone.sources import local, youtube
from undertone.web.app import _system_folder, create_app

from test_sources import BASE, _mp3, connect_oauth, hd, owner


# ------------------------------------------------------------------ H1: strict duplicate rule
def test_versions_never_merge_with_the_original():
    for other in ("Hold On (Live)", "Hold On (Acoustic)", "Hold On - Remix", "Hold On (Sped Up)",
                  "Hold On (Slowed + Reverb)", "Hold On - Live at Wembley", "Hold On (Radio Edit)",
                  "Hold On (Instrumental)", "Hold On - Sped Up", "Hold On (Remastered 2011)", "Hold On (8D Audio)"):
        assert match.group_key("Hold On", ["Band"]) != match.group_key(other, ["Band"]), other
    # noise is still ignored
    assert match.group_key("Hold On (Official Video)", ["Band - Topic"]) == match.group_key("Hold On", ["Band"])
    assert match.group_key("Hold On (feat. Someone)", ["Band"]) == match.group_key("Hold On", ["Band"])
    # no artist, no key
    assert match.group_key("01", [""]) == "" and match.group_key("Track 01", []) == ""


def test_same_song_needs_isrc_or_artist_title_and_close_durations():
    a = {"title": "Intro", "artists": ["Band"], "duration_ms": 60_000}
    assert match.same_song(a, dict(a, duration_ms=61_500))
    assert not match.same_song(a, dict(a, duration_ms=95_000))  # another album's "Intro"
    assert not match.same_song(a, dict(a, duration_ms=None))  # unknown duration
    assert not match.same_song(dict(a, isrc="USAAA1111111"), dict(a, isrc="USBBB2222222"))
    assert match.same_song(dict(a, isrc="USAAA1111111"), {"title": "x", "artists": [], "isrc": "USAAA1111111"})


def test_score_rejects_a_different_version():
    t = {"title": "Hold On", "artists": ["Band"], "duration_ms": 200_000}
    assert match.score(t, {"title": "Hold On (Club Remix)", "artists": ["Band"], "duration_ms": 200_000}) == 0
    assert match.score(t, {"title": "Hold On", "artists": ["Band"], "duration_ms": 200_000}) > 0


def test_untagged_local_files_do_not_collapse(data_dir, tmp_path):
    pytest.importorskip("mutagen")
    root = tmp_path / "Music"
    for album in ("Album A", "Album B", "Album C"):
        (root / album).mkdir(parents=True)
        _mp3(root / album / "Track 01.mp3")
    sources.save_settings_for("local", {"folder": str(root)})
    con = storage.connect()
    r = sources.get("local").sync(con)
    assert r["source_songs"] == 3 and len(catalog.all_items(con)) == 3


def test_resolve_does_not_use_a_remix_as_the_own_copy(data_dir):
    con = storage.connect()
    storage.upsert_source_track(con, "tidal", "orig", title="Hold On", artists=["Band"], duration_ms=200_000,
                                isrc="USAAA1111111")
    storage.upsert_source_track(con, "youtube", "remixvid", title="Hold On (Club Remix)", artists=["Band"],
                                duration_ms=380_000)
    con.commit()
    res = sources.resolve(con, ["tidal:orig"], "youtube", src=None, search=False)
    assert not any(m.get("target") == "remixvid" for m in res["matched"])


def test_regroup_migration_unmerges_and_keeps_analyses(data_dir):
    con = storage.connect()
    storage.upsert_source_track(con, "spotify", "s1", title="Hold On", artists=["Band"], duration_ms=200_000)
    storage.upsert_source_track(con, "youtube", "y1", title="Hold On (Live)", artists=["Band"], duration_ms=260_000)
    storage.upsert_source_track(con, "tidal", "t1", title="Hold On", artists=["Band"], duration_ms=200_900)
    # what 1.1.0 stored: one loose group for all three, analysed through the Spotify copy
    con.execute("UPDATE tracks SET group_id='band|hold on'")
    con.execute("INSERT INTO analysis(track_id, moods, languages, version, basis) "
                "VALUES('spotify:s1','{\"love\":2}','[\"en\"]',1,'lyrics')")
    con.execute("PRAGMA user_version=3")
    con.commit()
    con.close()
    storage.reset_init_cache()
    con = storage.connect()
    groups = dict(con.execute("SELECT id, group_id FROM tracks").fetchall())
    assert groups["spotify:s1"] == groups["tidal:t1"] != groups["youtube:y1"]
    assert con.execute("SELECT COUNT(*) FROM analysis").fetchone()[0] == 1
    items = {i["title"]: i for i in catalog.all_items(con)}
    assert len(items) == 2 and items["Hold On"]["analysed"] and not items["Hold On (Live)"]["analysed"]
    assert con.execute("PRAGMA user_version").fetchone()[0] >= 4


# ------------------------------------------------------------------ H2 / M8: 1.0 -> 1.1 data and keychain
class FakeKeyring:
    def __init__(self):
        self.d = {}

    def get_password(self, s, u):
        return self.d.get((s, u))

    def set_password(self, s, u, p):
        self.d[(s, u)] = p

    def delete_password(self, s, u):
        self.d.pop((s, u), None)


def _old_hash(path):
    return hashlib.sha256(str(path.resolve()).lower().encode()).hexdigest()[:12]


def test_keyring_migration_after_the_folder_rename(tmp_path, monkeypatch):
    kr = FakeKeyring()
    appdata = tmp_path / "AppData"
    old = appdata / "moodlist"
    old.mkdir(parents=True)
    monkeypatch.delenv("UNDERTONE_DATA", raising=False)
    monkeypatch.delenv("MOODLIST_DATA", raising=False)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("APPDATA", str(appdata))
    legacy = f"moodlist:{_old_hash(old)}"
    kr.set_password(legacy, "anthropic", json.dumps({"key": "sk-ant-x", "url": "https://api.anthropic.com"}))
    monkeypatch.setitem(keystore._keyring_state, "mod", kr)
    storage.reset_init_cache()
    d = config.data_dir()
    assert d.name == "undertone" and d.exists() and not old.exists()
    assert keystore.get_key("anthropic", "https://api.anthropic.com") == "sk-ant-x"
    assert (legacy, "anthropic") not in kr.d  # moved, not copied


def test_moodlist_data_falls_back_to_the_moved_folder(tmp_path, monkeypatch):
    """The server upgrade moves /var/lib/moodlist to /var/lib/undertone; an old MOODLIST_DATA still works."""
    kr = FakeKeyring()
    old, new = tmp_path / "lib" / "moodlist", tmp_path / "lib" / "undertone"
    new.mkdir(parents=True)
    monkeypatch.delenv("UNDERTONE_DATA", raising=False)
    monkeypatch.setenv("MOODLIST_DATA", str(old))
    legacy = f"moodlist:{_old_hash(old)}"
    kr.set_password(legacy, "openai", json.dumps({"key": "sk-x", "url": "https://api.openai.com"}))
    monkeypatch.setitem(keystore._keyring_state, "mod", kr)
    assert config.data_dir() == new
    assert keystore.get_key("openai", "https://api.openai.com") == "sk-x"


def test_legacy_db_rename_waits_for_a_busy_wal_and_keeps_it(data_dir):
    config.ensure_data_dir()
    old = config.legacy_db_path()
    w = sqlite3.connect(str(old))
    w.execute("PRAGMA journal_mode=WAL")
    w.execute("PRAGMA wal_autocheckpoint=0")
    w.execute("CREATE TABLE t(x)")
    w.execute("INSERT INTO t VALUES (1)")
    w.commit()
    reader = sqlite3.connect(str(old))
    reader.execute("BEGIN")
    reader.execute("SELECT * FROM t").fetchall()  # an old process still reading: checkpoint is busy
    w.execute("INSERT INTO t VALUES (2)")
    w.commit()
    storage._migrate_legacy_db()
    assert old.exists() and not config.db_path().exists()
    reader.rollback()
    reader.close()
    w.close()
    storage._migrate_legacy_db()
    new = config.db_path()
    assert new.exists() and not old.exists()
    assert not old.with_name(old.name + "-wal").exists()
    c = sqlite3.connect(str(new))
    assert [r[0] for r in c.execute("SELECT x FROM t ORDER BY x")] == [1, 2]
    c.close()


# ------------------------------------------------------------------ M1 / M2: Apple connect page
def test_apple_connect_page_is_sandboxed(demo, monkeypatch):
    from undertone.sources import apple
    sources.save_settings_for("apple", {"enabled": True})
    monkeypatch.setattr(apple.AppleSource, "dev_token", lambda self: "DEV'<x>")
    app = create_app()
    c = owner(app)
    assert c.get("/connect/apple?nonce=bad").status_code == 400
    r = c.get("/connect/apple?nonce=" + "a" * 32)
    csp = r.headers["content-security-policy"]
    assert csp.startswith("sandbox allow-scripts allow-popups;") and "allow-same-origin" not in csp
    assert "content='DEV&#x27;&lt;x&gt;'" in r.text  # escaped, inline
    assert "undertone-apple-token" in r.text and "'nonce-" in csp
    assert r.headers["cross-origin-opener-policy"] == "unsafe-none"
    assert c.get("/").headers["cross-origin-opener-policy"] == "same-origin-allow-popups"
    assert c.get("/api/sources").headers["cross-origin-opener-policy"] == "same-origin"


# ------------------------------------------------------------------ M3 / M5: local folder
def test_local_disconnect_clears_the_folder(demo, tmp_path):
    (tmp_path / "m").mkdir()
    app = create_app()
    c = owner(app)
    h = hd(c)
    assert c.put("/api/sources/local", json={"folder": str(tmp_path / "m")}, headers=h).status_code == 200
    assert c.post("/api/sources/local/disconnect", json={}, headers=h).status_code == 200
    st = {s["id"]: s for s in c.get("/api/sources").json()["sources"]}["local"]
    assert st["connected"] is False and not st["settings"].get("folder")


def test_paired_phone_sees_no_paths_and_m3u8_is_relative(demo, tmp_path):
    pytest.importorskip("mutagen")
    root = tmp_path / "SecretUserName" / "Music"
    root.mkdir(parents=True)
    _mp3(root / "a.mp3", "Low Tide\r/etc/passwd", "Nadia")
    sources.save_settings_for("local", {"folder": str(root)})
    con = storage.connect()
    sources.get("local").sync(con)
    tid = con.execute("SELECT id FROM tracks WHERE source='local'").fetchone()[0]
    con.close()
    app = create_app(lan=True, allowed_hosts={"127.0.0.1:8888", "192.168.1.5:8888"})
    phone = TestClient(app, base_url="http://192.168.1.5:8888", client=("192.168.1.20", 1))
    phone.post("/api/pair", json={"code": app.state.security.current_code()})
    ph = hd(phone, "http://192.168.1.5:8888")
    assert "SecretUserName" not in phone.get("/api/sources").text
    m3u = phone.post("/api/playlists/export", json={"format": "m3u8", "track_ids": [tid]}, headers=ph)
    assert m3u.status_code == 200 and "SecretUserName" not in m3u.text and "\r" not in m3u.text
    assert m3u.text.splitlines()[-1] == "a.mp3"
    assert all(not line.startswith("/etc") for line in m3u.text.splitlines())


def test_m3u8_skips_paths_with_newlines_and_outside_the_folder(tmp_path):
    root = tmp_path / "Music"
    ents = [{"title": "ok", "artists": ["A"], "path": str(root / "x.mp3")},
            {"title": "nl\r\n/etc/passwd", "artists": ["A"], "path": str(root / "a\nb.mp3")},
            {"title": "out", "artists": ["A"], "path": str(tmp_path / "y.mp3")}]
    text, missing = local.export_m3u8("Mix\r\n#EXTINF:evil", ents, root=str(root))
    assert text.splitlines()[0] == "#EXTM3U" and "#EXTINF:evil" not in text.splitlines()
    assert text.splitlines()[-1] == "x.mp3" and len(missing) == 2 and "/etc" not in text


def test_scan_skips_links_and_hosted_refuses_system_folders(tmp_path):
    from pathlib import Path
    import os
    for p in ("/", "/proc", "/sys/class", "/etc") + (("C:/",) if os.name == "nt" else ()):   # a drive root only exists on Windows
        assert _system_folder(Path(p)), p
    assert not _system_folder(tmp_path)


def test_https_only_song_links(data_dir):
    con = storage.connect()
    storage.upsert_source_track(con, "youtube", "v1", title="Low Tide", artists=["Nadia"], duration_ms=1,
                                url="javascript:alert(1)")
    storage.upsert_source_track(con, "youtube", "v2", title="High Tide", artists=["Nadia"], duration_ms=1,
                                url="https://music.youtube.com/watch?v=v2", album="A" * 2000)
    con.commit()
    urls = dict(con.execute("SELECT source_id, url FROM tracks").fetchall())
    assert urls["v1"] is None and urls["v2"].startswith("https://")
    assert len(con.execute("SELECT album FROM tracks WHERE source_id='v2'").fetchone()[0]) <= 500
    for it in catalog.all_items(con):
        assert all((s.get("url") or "https://").startswith("https://") for s in it["sources"])


# ------------------------------------------------------------------ M4: Content-Type
def test_tidal_posts_keep_the_json_api_content_type(data_dir, http):
    src = connect_oauth("tidal")
    http.add("POST", "openapi.tidal.com/v2/playlists?", {"data": {"id": "P1"}})
    http.add("POST", "relationships/items", (204, b""))
    src.create_playlist("x", ["1", "2"])
    cts = [c["headers"].get("Content-Type") for c in http.calls if c["method"] == "POST"]
    assert cts and all(ct == "application/vnd.api+json" for ct in cts)


# ------------------------------------------------------------------ M6: YouTube quota and scopes
def test_youtube_search_uses_the_search_bucket(data_dir, http):
    """Google's quota docs: search.list draws on its own 100-calls/day bucket; videos.list costs 1 unit."""
    src = connect_oauth("youtube")
    http.add("GET", "youtube/v3/search", {"items": [{"id": {"videoId": "v1"}}]})
    http.add("GET", "youtube/v3/videos", {"items": []})
    src.find({"title": "a", "artists": ["b"]})
    assert src.quota.used() == {**src.quota.used(), "units": 1, "searches": 1}
    est = src.quota_estimate(10, 10)
    assert est["searches_needed"] == 10 and est["units_needed"] == 50 * 11 + 10


def test_youtube_counts_failed_attempts(data_dir, http):
    src = connect_oauth("youtube")
    http.add("GET", "youtube/v3/search", (500, {"error": {"message": "x"}}), (500, {"error": {"message": "x"}}),
             {"items": []})
    src.find({"title": "a", "artists": ["b"]})
    assert src.quota.used()["searches"] == 3


def test_youtube_is_readonly_until_asked_to_create(demo, http):
    connect_oauth("youtube")
    src = sources.get("youtube", f"{BASE}/callback/youtube", sleep=lambda s: None)
    src._save_token({"access_token": "AT", "refresh_token": "RT", "expires_in": 3600,
                     "scope": "https://www.googleapis.com/auth/youtube.readonly"})
    with pytest.raises(sources.SourceError) as e:
        src.create_playlist("x", ["v1"])
    assert e.value.code == "needs_write_scope"
    app = create_app()
    c = owner(app)
    h = hd(c)
    scope = lambda body: urllib.parse.parse_qs(urllib.parse.urlsplit(
        c.post("/api/sources/youtube/connect", json=body, headers=h).json()["url"]).query)["scope"][0].split()
    assert scope({}) == ["https://www.googleapis.com/auth/youtube.readonly"]
    assert "https://www.googleapis.com/auth/youtube" in scope({"write": True})


# ------------------------------------------------------------------ M7: negative match cache
def test_unmatched_results_expire_and_can_be_retried(data_dir, http):
    src = connect_oauth("youtube")
    con = storage.connect()
    storage.upsert_source_track(con, "spotify", "s1", title="Hold On", artists=["Band"], duration_ms=200_000)
    con.commit()
    http.add("GET", "youtube/v3/search", {"items": []})
    sources.resolve(con, ["spotify:s1"], "youtube", src=src)
    n = len(http.calls)
    sources.resolve(con, ["spotify:s1"], "youtube", src=src)
    assert len(http.calls) == n  # cached "no match"
    sources.resolve(con, ["spotify:s1"], "youtube", src=src, retry_unmatched=True)
    assert len(http.calls) > n
    n = len(http.calls)
    con.execute("UPDATE source_links SET matched_at=?", (time.time() - 31 * 86400,))
    con.commit()
    sources.resolve(con, ["spotify:s1"], "youtube", src=src)
    assert len(http.calls) > n  # older than 30 days: searched again


# ------------------------------------------------------------------ LOW: OAuth lifecycle
def test_refresh_keeps_the_token_unless_the_grant_is_revoked(data_dir, http):
    src = connect_oauth("youtube")
    tok = src._load_token()
    tok["expires_at"] = 0
    config.save_json(src._token_path(), tok, private=True)
    http.add("POST", "oauth2.googleapis.com/token", (400, {"error": "invalid_client"}), (400, {"error": "invalid_grant"}))
    with pytest.raises(sources.SourceError):
        src.access_token()
    assert src.connected()  # a wrong client secret is fixable: keep the refresh token
    with pytest.raises(sources.NotConnected):
        src.access_token()
    assert not src.connected()


def test_oauth_states_expire_and_are_bound_to_their_platform(demo, http, monkeypatch):
    app = create_app()
    c = owner(app)
    h = hd(c)
    c.put("/api/sources/tidal", json={"client_id": "tidal-client-123"}, headers=h)
    http.add("POST", "auth.tidal.com/v1/oauth2/token", {"access_token": "AT", "refresh_token": "RT"})

    def state():
        url = c.post("/api/sources/tidal/connect", headers=h).json()["url"]
        return urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["state"][0]

    st = state()
    assert c.get(f"/callback?code=abc&state={st}").status_code == 400  # a TIDAL state on the Spotify callback
    assert c.get(f"/callback/tidal?code=abc&state={st}").status_code == 400  # and it was used up
    st = state()
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 11 * 60)
    assert c.get(f"/callback/tidal?code=abc&state={st}").status_code == 400
    monkeypatch.setattr(time, "time", real)
    assert c.get(f"/callback/tidal?code=abc&state={state()}").status_code == 200


def test_disconnect_can_revoke_and_forget_credentials(demo, http):
    connect_oauth("youtube")
    http.add("POST", "oauth2.googleapis.com/revoke", (200, {}))
    app = create_app()
    c = owner(app)
    h = hd(c)
    r = c.post("/api/sources/youtube/disconnect", json={"delete_data": True, "forget_credentials": True}, headers=h)
    assert r.status_code == 200
    assert any("oauth2.googleapis.com/revoke" in x["url"] for x in http.calls)
    assert keystore.get_key("source:youtube", youtube.YouTubeSource.TOKEN_URL) is None
    assert not sources.settings_for("youtube").get("client_id")


def test_disconnect_keeps_credentials_by_default(demo, http):
    connect_oauth("youtube")
    http.add("POST", "oauth2.googleapis.com/revoke", (200, {}))
    app = create_app()
    c = owner(app)
    c.post("/api/sources/youtube/disconnect", json={}, headers=hd(c))
    assert keystore.get_key("source:youtube", youtube.YouTubeSource.TOKEN_URL) == "sec"
    assert not sources.get("youtube").connected()


def test_removing_one_platform_keeps_the_shared_analysis(data_dir):
    con = storage.connect()
    storage.upsert_source_track(con, "youtube", "v1", title="Low Tide", artists=["Nadia"], duration_ms=200000)
    storage.upsert_source_track(con, "tidal", "t1", title="Low Tide", artists=["Nadia"], duration_ms=200000)
    con.execute("INSERT INTO analysis(track_id, moods, languages, version, basis) "
                "VALUES('youtube:v1','{\"love\":2}','[\"en\"]',1,'lyrics')")
    con.commit()
    storage.delete_source_data(con, "youtube")
    items = catalog.all_items(con)
    assert len(items) == 1 and items[0]["analysed"] is True


# ------------------------------------------------------------------ LOW: CLI and CSV
def test_cli_source_config_validates_like_the_web(data_dir):
    for bad in (["apple", "--set", "storefront=USA"], ["apple", "--set", "team_id=abc"],
                ["tidal", "--set", "country=1"], ["youtube", "--set", "client_id=x"]):
        with pytest.raises(SystemExit):
            cli.main(["source-config", *bad])
    cli.main(["source-config", "tidal", "--set", "country=gb"])
    assert sources.settings_for("tidal")["country"] == "GB"


@pytest.mark.parametrize("value,safe", [
    ("=1+1", "'=1+1"), (" =1+1", "' =1+1"), ("\n=1", "'\n=1"), ("\t1", "'\t1"), ("--1", "'--1"),
    ("@x", "'@x"), ("-2+3", "'-2+3"), ("\uff1d1+1", "'\uff1d1+1"), ("|cmd", "'|cmd"),
    ("-1", "-1"), ("+1", "+1"), ("0", "0"), ("-1.5", "-1.5"), ("Low Tide", "Low Tide"), ("", "")])
def test_csv_cells_cannot_start_a_formula(value, safe):
    assert local._csv_safe(value) == safe
