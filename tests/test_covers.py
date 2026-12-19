"""Cover art: capture per source, the /api/art fetch policy, the cache, migration and the backfill."""
import json
import sqlite3
import time

import pytest
from starlette.testclient import TestClient

from undertone import art, config, net, sources, storage
from undertone.net import Response
from undertone.web.app import create_app

BASE = "http://127.0.0.1:8888"
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 200
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 100


@pytest.fixture(autouse=True)
def _no_dns(monkeypatch):
    monkeypatch.setattr(art, "resolves_public", lambda host: True)


def spotify_login():
    config.save_json(config.token_path(), {"access_token": "AT", "refresh_token": "RT", "scope": "user-library-read",
                                           "expires_at": time.time() + 3600}, private=True)
    config.update_settings({"client_id": "c" * 32})


def sp_track(i, images=True):
    t = {"id": f"{i:022d}", "uri": f"spotify:track:{i:022d}", "name": f"Song {i}", "artists": [{"name": "Band"}],
         "album": {"name": "LP"}, "duration_ms": 1000 * i}
    if images:
        t["album"]["images"] = [{"url": f"https://i.scdn.co/image/big{i}", "width": 640, "height": 640},
                                {"url": f"https://i.scdn.co/image/mid{i}", "width": 300, "height": 300},
                                {"url": f"https://i.scdn.co/image/small{i}", "width": 64, "height": 64}]
    return t


# ================================================================ URL policy
@pytest.mark.parametrize("url", [
    "https://i.scdn.co/image/ab67616d00001e02", "https://mosaic.scdn.co/300/abc", "https://i.ytimg.com/vi/x/hqdefault.jpg",
    "https://lh3.googleusercontent.com/abc=w300", "https://yt3.ggpht.com/abc", "https://lh5.ggpht.com/abc",
    "https://resources.tidal.com/images/aa/bb/320x320.jpg", "https://is1-ssl.mzstatic.com/image/thumb/a/300x300bb.jpg",
    "https://lastfm.freetls.fastly.net/i/u/300x300/abc.png"])
def test_allowlisted_urls(url):
    assert art.check_url(url)


@pytest.mark.parametrize("url", [
    "http://i.scdn.co/image/x",                 # not https
    "https://evil.com/x.jpg", "https://i.scdn.co.evil.com/x", "https://scdn.co/x", "https://mzstatic.com/x",
    "https://evilmzstatic.com/x",               # suffix without the dot
    "https://user:pw@i.scdn.co/x", "https://i.scdn.co@evil.com/x", "https://i.scdn.co:8443/x",
    "https://i.scdn.co:443/x",                  # explicit ports are refused too
    "https://127.0.0.1/x", "https://[::1]/x", "https://169.254.169.254/latest", "https://0x7f000001/x",
    "file:///etc/passwd", "javascript:alert(1)", "https://i.scdn.co/x y", "https://i.scdn.co\\@evil.com/",
    "//i.scdn.co/x", "", None, 42])
def test_refused_urls(url):
    assert art.check_url(url) is None


# ============================================================ capture per source
def test_capture_spotify_prefers_300_and_64():
    assert art.spotify_art(sp_track(1)) == ("https://i.scdn.co/image/mid1", "https://i.scdn.co/image/small1")
    assert art.spotify_art(sp_track(1, images=False)) == (None, None)


def test_capture_youtube_thumbnails():
    sn = {"thumbnails": {"default": {"url": "https://i.ytimg.com/vi/a/default.jpg"},
                         "medium": {"url": "https://i.ytimg.com/vi/a/mqdefault.jpg"},
                         "high": {"url": "https://i.ytimg.com/vi/a/hqdefault.jpg"}}}
    assert art.youtube_art(sn) == ("https://i.ytimg.com/vi/a/hqdefault.jpg", "https://i.ytimg.com/vi/a/default.jpg")
    assert art.youtube_art({"thumbnails": {"high": {"url": "https://evil.example/x.jpg"}}}) == (None, None)


def test_capture_tidal_shapes():
    links = {"attributes": {"imageLinks": [{"href": "https://resources.tidal.com/images/a/b/640x640.jpg", "meta": {"width": 640}},
                                           {"href": "https://resources.tidal.com/images/a/b/320x320.jpg", "meta": {"width": 320}},
                                           {"href": "https://resources.tidal.com/images/a/b/80x80.jpg", "meta": {"width": 80}}]}}
    assert art.tidal_art(links) == ("https://resources.tidal.com/images/a/b/320x320.jpg",
                                    "https://resources.tidal.com/images/a/b/80x80.jpg")
    album = {"id": "1", "relationships": {"coverArt": {"data": [{"id": "aw1", "type": "artworks"}]}}}
    artworks = {"aw1": {"attributes": {"files": [{"href": "https://resources.tidal.com/images/c/d/320x320.jpg",
                                                  "meta": {"width": 320, "height": 320}}]}}}
    assert art.tidal_art(album, artworks)[0] == "https://resources.tidal.com/images/c/d/320x320.jpg"
    v1 = {"attributes": {"cover": "0dfd3368-3aa1-49a3-935f-10ffb39803c0"}}
    assert art.tidal_art(v1) == ("https://resources.tidal.com/images/0dfd3368/3aa1/49a3/935f/10ffb39803c0/320x320.jpg",
                                 "https://resources.tidal.com/images/0dfd3368/3aa1/49a3/935f/10ffb39803c0/80x80.jpg")
    assert art.tidal_art({"attributes": {"cover": "../../etc"}}) == (None, None)


def test_capture_apple_template():
    big, small = art.apple_art({"url": "https://is1-ssl.mzstatic.com/image/thumb/Music/x/{w}x{h}bb.jpg", "width": 3000})
    assert big.endswith("/300x300bb.jpg") and small.endswith("/64x64bb.jpg")
    assert art.apple_art({"url": "https://evil.example/{w}x{h}.jpg"}) == (None, None)


def test_capture_lastfm_ignores_placeholder():
    ph = [{"#text": f"https://lastfm.freetls.fastly.net/i/u/300x300/{art.LASTFM_PLACEHOLDER}.png", "size": "extralarge"}]
    assert art.lastfm_art(ph) == (None, None)
    real = [{"#text": "https://lastfm.freetls.fastly.net/i/u/64s/abc.png", "size": "medium"},
            {"#text": "https://lastfm.freetls.fastly.net/i/u/300x300/abc.png", "size": "extralarge"}]
    assert art.lastfm_art(real) == ("https://lastfm.freetls.fastly.net/i/u/300x300/abc.png",
                                    "https://lastfm.freetls.fastly.net/i/u/64s/abc.png")


def test_spotify_sync_stores_art(data_dir, http):
    from undertone import spotify
    spotify_login()
    http.add("GET", "/me/tracks?limit=50", {"items": [{"track": sp_track(1), "added_at": "2026-01-01T00:00:00Z"}],
                                            "next": None, "total": 1})
    con = storage.connect()
    spotify.sync(con, sp=spotify.Spotify(sleep=lambda s: None))
    r = con.execute("SELECT art_url, art_small FROM tracks WHERE id=?", (f"{1:022d}",)).fetchone()
    assert (r["art_url"], r["art_small"]) == ("https://i.scdn.co/image/mid1", "https://i.scdn.co/image/small1")
    # a later response without images keeps the stored cover
    storage.upsert_track(con, sp_track(1, images=False))
    assert con.execute("SELECT art_url FROM tracks").fetchone()[0] == "https://i.scdn.co/image/mid1"


def test_upsert_source_track_refuses_bad_art(data_dir):
    con = storage.connect()
    tid = storage.upsert_source_track(con, "lastfm", "x", title="T", artists=["A"],
                                      art=("https://evil.example/a.jpg", "https://evil.example/b.jpg"))
    assert con.execute("SELECT art_url, art_small FROM tracks WHERE id=?", (tid,)).fetchone()[:] == (None, None)


def test_local_embedded_art(data_dir, tmp_path):
    mutagen = pytest.importorskip("mutagen")
    from mutagen.id3 import APIC, ID3, TIT2
    music = tmp_path / "music"
    music.mkdir()
    f = music / "Band - Song.mp3"
    frame = b"\xff\xfb\x90\x64" + b"\x00" * 413  # MPEG-1 Layer III, 128 kbps, 44.1 kHz
    f.write_bytes(frame * 20)
    tags = ID3()
    tags.add(TIT2(encoding=3, text="Song"))
    tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="cover", data=JPEG))
    tags.save(str(f))
    assert art.extract_embedded(f) == JPEG
    sources.save_settings_for("local", {"folder": str(music)})
    con = storage.connect()
    sources.get("local").sync(con)
    ref = con.execute("SELECT art_url FROM tracks WHERE source='local'").fetchone()[0]
    assert ref.startswith("local:") and art.local_file(ref).read_bytes() == JPEG
    got = art.image_for(con, con.execute("SELECT id FROM tracks").fetchone()[0])
    assert got[0] == JPEG and got[1] == "image/jpeg"
    assert art.local_file("local:../../token.json") is None


# ============================================================ fetch policy
def fake(monkeypatch, handler):
    calls = []

    def transport(method, url, headers, body, timeout, follow_redirects=True, max_bytes=None):
        calls.append({"url": url, "follow_redirects": follow_redirects, "max_bytes": max_bytes, "headers": headers})
        return handler(url)
    monkeypatch.setattr(net, "transport", transport)
    return calls


def test_fetch_ok_never_follows_redirects_itself(data_dir, monkeypatch):
    calls = fake(monkeypatch, lambda u: Response(200, {"Content-Type": "text/html"}, JPEG))
    data, ctype = art.fetch("https://i.scdn.co/image/x")
    assert data == JPEG and ctype == "image/jpeg"  # the type comes from the bytes, not the server's header
    assert calls[0]["follow_redirects"] is False and calls[0]["max_bytes"] == art.MAX_BYTES
    assert "Cookie" not in calls[0]["headers"] and "Authorization" not in calls[0]["headers"]


def test_redirect_to_other_allowlisted_host_is_followed(data_dir, monkeypatch):
    def h(u):
        if "i.scdn.co" in u:
            return Response(302, {"Location": "https://mosaic.scdn.co/img"}, b"")
        return Response(200, {}, PNG)
    calls = fake(monkeypatch, h)
    assert art.fetch("https://i.scdn.co/image/x")[1] == "image/png"
    assert [c["url"] for c in calls] == ["https://i.scdn.co/image/x", "https://mosaic.scdn.co/img"]


@pytest.mark.parametrize("loc", ["http://i.scdn.co/x", "https://169.254.169.254/latest/meta-data",
                                 "https://localhost/x", "https://evil.example/x.jpg", "//evil.example/x",
                                 "https://i.scdn.co:8080/x", "file:///etc/passwd"])
def test_redirect_to_disallowed_target_is_refused(data_dir, monkeypatch, loc):
    calls = fake(monkeypatch, lambda u: Response(301, {"Location": loc}, b""))
    with pytest.raises(art.FetchError):
        art.fetch("https://i.scdn.co/image/x")
    assert len(calls) == 1  # the disallowed target was never contacted


def test_redirect_loop_is_capped(data_dir, monkeypatch):
    calls = fake(monkeypatch, lambda u: Response(302, {"Location": "https://i.scdn.co/again"}, b""))
    with pytest.raises(art.FetchError):
        art.fetch("https://i.scdn.co/image/x")
    assert len(calls) == art.MAX_REDIRECTS + 1


def test_non_image_and_oversize_are_refused(data_dir, monkeypatch):
    fake(monkeypatch, lambda u: Response(200, {"Content-Type": "image/jpeg"}, b"<svg onload=alert(1)>"))
    with pytest.raises(art.FetchError):
        art.fetch("https://i.scdn.co/a")
    fake(monkeypatch, lambda u: Response(200, {}, JPEG + b"\x00" * art.MAX_BYTES))
    with pytest.raises(art.FetchError):
        art.fetch("https://i.scdn.co/b")
    fake(monkeypatch, lambda u: Response(0, {}, b"response too large"))  # what net returns past max_bytes
    with pytest.raises(art.FetchError):
        art.fetch("https://i.scdn.co/c")


def test_private_dns_answer_is_refused(data_dir, monkeypatch):
    monkeypatch.setattr(art, "resolves_public", lambda host: False)
    calls = fake(monkeypatch, lambda u: Response(200, {}, JPEG))
    with pytest.raises(art.FetchError):
        art.fetch("https://i.scdn.co/a")
    assert not calls


def test_real_resolver_rejects_private_addresses(monkeypatch):
    import socket
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("10.0.0.5", 443))])
    assert art._resolves_public("i.scdn.co") is False
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("151.101.2.248", 443))])
    assert art._resolves_public("i.scdn.co") is True


def test_cache_hit_and_negative_cache(data_dir, monkeypatch):
    calls = fake(monkeypatch, lambda u: Response(200, {}, JPEG))
    assert art.cached("https://i.scdn.co/a")[0] == JPEG
    assert art.cached("https://i.scdn.co/a")[0] == JPEG
    assert len(calls) == 1
    calls = fake(monkeypatch, lambda u: Response(404, {}, b""))
    assert art.cached("https://i.scdn.co/missing") is None
    assert art.cached("https://i.scdn.co/missing") is None
    assert len(calls) == 1  # remembered as missing


def test_cache_eviction_keeps_recent(data_dir):
    d = art.cache_dir()
    d.mkdir(parents=True)
    now = time.time()
    for i in range(10):
        p = d / f"f{i}"
        p.write_bytes(b"x" * 1000)
        import os
        os.utime(p, (now - 1000 + i, now - 1000 + i))
    removed = art.evict(limit=5000)
    left = sorted(p.name for p in d.iterdir())
    assert removed == 6 and left == ["f6", "f7", "f8", "f9"]


# ================================================================ endpoint
@pytest.fixture
def client(data_dir):
    app = create_app()
    c = TestClient(app, base_url=BASE, client=("127.0.0.1", 50000))
    r = c.get(f"/?token={app.state.security.launch_token}", follow_redirects=False)
    assert r.status_code == 303
    return c


def test_art_endpoint(client, monkeypatch):
    con = storage.connect()
    storage.upsert_track(con, sp_track(7))
    con.commit()
    tid = f"{7:022d}"
    calls = fake(monkeypatch, lambda u: Response(200, {}, JPEG))
    item = client.get("/api/library").json()["items"][0]
    assert item["art"] == art.version("https://i.scdn.co/image/mid7")
    r = client.get(f"/api/art/{tid}?s=300&v={item['art']}&url=https://evil.example/x")
    assert r.status_code == 200 and r.content == JPEG and r.headers["content-type"] == "image/jpeg"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["cache-control"] == "private, max-age=31536000, immutable"
    assert "no-store" not in r.headers["cache-control"]
    assert [c["url"] for c in calls] == ["https://i.scdn.co/image/mid7"]  # the URL came from the database
    assert client.get(f"/api/art/{tid}?s=64").headers["cache-control"] == "private, max-age=3600"
    assert calls[-1]["url"] == "https://i.scdn.co/image/small7"
    again = client.get(f"/api/art/{tid}?s=300&v={item['art']}", headers={"If-None-Match": r.headers["etag"]})
    assert again.status_code == 304
    assert client.get("/api/art/" + "9" * 22).status_code == 404
    assert client.get("/api/art/..%2F..%2Fetc").status_code in (400, 404)
    assert client.get("/api/tracks/" + tid).json()["art"] == item["art"]


def test_art_endpoint_requires_session(data_dir):
    c = TestClient(create_app(), base_url=BASE, client=("127.0.0.1", 50000))
    assert c.get("/api/art/" + "1" * 22).status_code == 401


def test_art_off_setting(client, monkeypatch):
    con = storage.connect()
    storage.upsert_track(con, sp_track(8))
    con.commit()
    config.update_settings({"covers": {"enabled": False}})
    calls = fake(monkeypatch, lambda u: Response(200, {}, JPEG))
    assert client.get("/api/library").json()["items"][0]["art"] is None
    assert client.get(f"/api/art/{8:022d}").status_code == 404
    assert not calls


def test_grouped_song_uses_another_copys_art(data_dir):
    con = storage.connect()
    storage.upsert_track(con, sp_track(3, images=False))
    yt = storage.upsert_source_track(con, "youtube", "vid", title="Song 3", artists=["Band"], duration_ms=3000,
                                     art=("https://i.ytimg.com/vi/vid/hqdefault.jpg", None))
    assert art.for_track(con, f"{3:022d}")[0] == "https://i.ytimg.com/vi/vid/hqdefault.jpg"
    assert art.for_track(con, yt)[0] == "https://i.ytimg.com/vi/vid/hqdefault.jpg"


# ================================================================ migration
def test_old_database_upgrades_in_place(data_dir):
    config.ensure_data_dir()
    old = sqlite3.connect(str(config.db_path()))
    old.executescript("""CREATE TABLE tracks (id TEXT PRIMARY KEY, uri TEXT, name TEXT, artists TEXT, album TEXT,
        duration_ms INTEGER, explicit INTEGER, popularity INTEGER, added_at TEXT, isrc TEXT, liked INTEGER DEFAULT 1);
        INSERT INTO tracks(id, name, artists, liked) VALUES ('0000000000000000000001', 'Old', '["A"]', 1);""")
    old.execute("PRAGMA user_version=3")
    old.commit()
    old.close()
    con = storage.connect()
    cols = {r[1] for r in con.execute("PRAGMA table_info(tracks)")}
    assert {"art_url", "art_small", "art_checked"} <= cols
    assert con.execute("SELECT name FROM tracks").fetchone()[0] == "Old"
    assert [r["id"] for r in storage.art_pending(con)] == ["0000000000000000000001"]


# ================================================================ backfill
def test_backfill_batches_spotify_by_50(data_dir, http):
    spotify_login()
    con = storage.connect()
    for i in range(1, 121):
        storage.upsert_track(con, sp_track(i, images=False))
    con.commit()

    def several(method, url, headers, body):
        ids = url.split("ids=")[1].split(",")
        assert len(ids) <= 50
        return {"tracks": [sp_track(int(i)) if int(i) % 10 else None for i in ids]}  # every 10th: no answer
    http.add("GET", "/v1/tracks?ids=", several)
    prog = []
    r = art.backfill(con, progress=lambda d, t: prog.append((d, t)))
    batches = [c for c in http.calls if "/v1/tracks?ids=" in c["url"]]
    assert len(batches) == 3 and r["found"] == 108 and r["checked"] == 120
    assert prog[-1] == (120, 120)
    assert storage.art_pending(con) == []  # songs without art are not retried right away
    assert art.backfill(con)["checked"] == 0


def test_backfill_spotify_429_then_fallback_to_liked_songs(data_dir, http):
    spotify_login()
    con = storage.connect()
    storage.upsert_track(con, sp_track(1, images=False))
    con.commit()
    src = sources.get("spotify", sleep=lambda s: None)
    http.add("GET", "/v1/tracks?ids=", (429, {}, {"Retry-After": "1"}), (403, {"error": "forbidden"}))
    http.add("GET", "/me/tracks?limit=50", {"items": [{"track": sp_track(1)}], "next": None})
    rows = storage.art_pending(con)
    got = src.fetch_art(rows)
    assert got == {f"{1:022d}": ("https://i.scdn.co/image/mid1", "https://i.scdn.co/image/small1")}
    assert sum("/v1/tracks?ids=" in c["url"] for c in http.calls) == 2


def test_backfill_youtube_respects_quota(data_dir, http):
    from tests.test_sources import connect_oauth
    from undertone.sources import youtube
    connect_oauth("youtube")
    con = storage.connect()
    for i in range(3):
        storage.upsert_source_track(con, "youtube", f"v{i}", title=f"T{i}", artists=["A"])
    con.commit()
    http.add("GET", "youtube/v3/videos?part=snippet&id=", {"items": [
        {"id": "v0", "snippet": {"thumbnails": {"high": {"url": "https://i.ytimg.com/vi/v0/hqdefault.jpg"}}}}]})
    r = art.backfill(con)
    assert r["found"] == 1 and r["checked"] == 3
    # nearly out of quota: nothing is spent and the songs stay pending
    youtube.Quota().add(units=youtube.DAILY_UNITS)
    storage.upsert_source_track(con, "youtube", "v9", title="T9", artists=["A"])
    con.commit()
    before = len(http.calls)
    r = art.backfill(con)
    assert r["sources"]["youtube"]["skipped"] == "quota" and len(http.calls) == before
    assert [x["id"] for x in storage.art_pending(con)] == ["youtube:v9"]


def test_art_job_runs_after_sync(data_dir, http):
    from undertone import jobs
    spotify_login()
    http.add("GET", "/me/tracks?limit=50", {"items": [{"track": sp_track(1, images=False)}], "next": None, "total": 1})
    http.add("GET", "/v1/tracks?ids=", {"tracks": [sp_track(1)]})
    mgr = jobs.JobManager()
    j = mgr.start("sync", {"source": "spotify"})
    mgr.wait(j["id"], 10)
    for _ in range(100):
        arts = [x for x in mgr.list() if x["kind"] == "art"]
        if arts and arts[0]["status"] != "running":
            break
        time.sleep(0.05)
    assert arts and arts[0]["status"] == "done" and arts[0]["result"]["found"] == 1
    con = storage.connect()
    assert con.execute("SELECT art_url FROM tracks").fetchone()[0] == "https://i.scdn.co/image/mid1"
