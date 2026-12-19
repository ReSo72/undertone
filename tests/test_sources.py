"""Music sources: matching/merging, each platform adapter (mocked HTTP), exports and the web API."""
import base64
import json
import time
import urllib.parse

import pytest
from starlette.testclient import TestClient

from undertone import catalog, config, keystore, match, sources, spotify, storage
from undertone.sources import apple, lastfm, local, tidal, youtube
from undertone.web.app import create_app

BASE = "http://127.0.0.1:8888"


def owner(app, base=BASE):
    c = TestClient(app, base_url=base, client=("127.0.0.1", 1))
    c.get(f"/?token={app.state.security.launch_token}", follow_redirects=False)
    return c


def hd(c, origin=BASE):
    return {"X-CSRF-Token": c.cookies.get("ml_csrf"), "Origin": origin}


def connect_oauth(sid, client_id="cid-123456789", secret="sec"):
    sources.save_settings_for(sid, {"client_id": client_id})
    src = sources.get(sid, f"{BASE}/callback/{sid}", sleep=lambda s: None)
    if secret:
        keystore.set_key(f"source:{sid}", secret, src.TOKEN_URL)
    scope = "https://www.googleapis.com/auth/youtube.readonly https://www.googleapis.com/auth/youtube" if sid == "youtube" else ""
    src._save_token({"access_token": "AT", "refresh_token": "RT", "expires_in": 3600, "scope": scope})
    return sources.get(sid, f"{BASE}/callback/{sid}", sleep=lambda s: None)


# ================================================================ matching
def test_group_key_merges_platform_spellings():
    assert match.group_key("Wait for the Ferry", ["The Paper Lanterns"]) == \
        match.group_key("Wait For The Ferry (Official Video)", ["Paper Lanterns - Topic"])
    assert match.group_key("رسالة من بعيد - Acoustic", ["ليال"]) != match.group_key("رسالة من بعيد", ["ليال"])
    assert match.split_video_title("Nadia Calder - Low Tide (Official Audio)") == ("Nadia Calder", "Low Tide (Official Audio)")
    assert match.split_video_title("Low Tide", "Nadia Calder - Topic") == ("Nadia Calder", "Low Tide")


def test_score_prefers_isrc_and_rejects_wrong_duration():
    t = {"title": "Low Tide", "artists": ["Nadia Calder"], "duration_ms": 200_000, "isrc": "USAAA0000001"}
    assert match.score(t, {"title": "x", "artists": ["y"], "isrc": "usaaa0000001"}) == 5.0
    assert match.score(t, {"title": "Low Tide", "artists": ["Nadia Calder"], "isrc": "GBBBB0000002"}) == 0.0
    t.pop("isrc")
    assert match.score(t, {"title": "Low Tide", "artists": ["Nadia Calder"], "duration_ms": 260_000}) == 0.0
    remaster = {"title": "Low Tide - Remastered", "artists": ["Nadia Calder"], "duration_ms": 201_000}
    good = {"title": "Low Tide (Official Audio)", "artists": ["Nadia Calder - Topic"], "duration_ms": 201_000}
    assert match.best(t, [{"title": "High Tide", "artists": ["Other"]}, remaster]) is None  # a different version
    assert match.best(t, [remaster, good]) is good


# ============================================================ merge/dedupe
def _spotify(con, tid, name, artist, dur=200_000, isrc=None):
    storage.upsert_track(con, {"id": tid, "name": name, "artists": [{"name": artist}], "duration_ms": dur,
                               "external_ids": {"isrc": isrc} if isrc else {}}, "2026-01-01T00:00:00Z")


def test_duplicates_merge_and_are_processed_once(data_dir):
    con = storage.connect()
    _spotify(con, "s" * 22, "Low Tide", "Nadia Calder")
    yt = storage.upsert_source_track(con, "youtube", "vid1", title="Low Tide", artists=["Nadia Calder"],
                                     duration_ms=201_000, url="https://music.youtube.com/watch?v=vid1")
    loc = storage.upsert_source_track(con, "local", "abc", title="Low Tide", artists=["Nadia Calder"], path="/m/low.flac",
                                      duration_ms=200_500)
    storage.upsert_source_track(con, "lastfm", "zzz", title="Other Song", artists=["Someone"])
    storage.save_lyrics(con, loc, "found", "local-tag", "words")
    con.commit()
    from undertone import analysis, lyrics
    items = catalog.all_items(con)
    assert len(items) == 2
    merged = next(i for i in items if i["title"] == "Low Tide")
    assert {s["source"] for s in merged["sources"]} == {"spotify", "youtube", "local"}
    assert merged["id"] == loc  # the copy with lyrics represents the song
    pending = {r["id"] for r in lyrics.pending_rows(con)}
    assert "s" * 22 not in pending and yt not in pending  # lyrics already found via the local file
    c = storage.counts(con)
    assert c["liked_songs"] == 2 and c["duplicates"] == 1 and c["by_source"]["youtube"] == 1
    analysis.store(con, analysis.validate_analysis({"id": loc, "moods": {"calm": 3}}))
    con.commit()
    assert {r["id"] for r in analysis.pending_rows(con)} == set()  # only the lastfm song, which has no lyrics yet


# ================================================================= YouTube
def test_youtube_auth_url_and_exchange(data_dir, http):
    sources.save_settings_for("youtube", {"client_id": "cid.apps.googleusercontent.com"})
    src = sources.get("youtube", f"{BASE}/callback/youtube")
    url, verifier, state = src.auth_url()
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
    assert url.startswith("https://accounts.google.com/o/oauth2/v2/auth")
    assert q["code_challenge_method"] == ["S256"] and q["access_type"] == ["offline"]
    assert q["redirect_uri"] == [f"{BASE}/callback/youtube"] and "youtube.readonly" in q["scope"][0]
    keystore.set_key("source:youtube", "GOCSPX-secret", youtube.YouTubeSource.TOKEN_URL)
    http.add("POST", "oauth2.googleapis.com/token", {"access_token": "AT", "refresh_token": "RT", "expires_in": 3599})
    src.exchange("the-code", verifier)
    form = urllib.parse.parse_qs(http.calls[-1]["raw"].decode())
    assert form["code_verifier"] == [verifier] and form["client_secret"] == ["GOCSPX-secret"]
    assert http.calls[-1]["follow_redirects"] is False
    assert src.connected()


def video(vid, title, channel, cat="10", dur="PT3M20S"):
    return {"id": vid, "snippet": {"title": title, "channelTitle": channel, "categoryId": cat,
                                   "publishedAt": "2026-01-01T00:00:00Z"}, "contentDetails": {"duration": dur}}


def test_youtube_sync_liked_music(data_dir, http):
    src = connect_oauth("youtube")
    http.add("GET", "youtube/v3/videos?part=snippet%2CcontentDetails&myRating=like&maxResults=50&pageToken=P2",
             {"items": [video("v3", "Low Tide", "Nadia Calder - Topic")], "pageInfo": {"totalResults": 3}})
    http.add("GET", "youtube/v3/videos?part=snippet%2CcontentDetails&myRating=like&maxResults=50",
             {"items": [video("v1", "Kite Theory - Open Road (Official Video)", "KiteTheoryVEVO"),
                        video("v2", "Funny cat compilation", "Cats", cat="15")],
              "nextPageToken": "P2", "pageInfo": {"totalResults": 3}})
    con = storage.connect()
    r = src.sync(con)
    assert r["source_songs"] == 2  # the non-music video is skipped
    row = con.execute("SELECT name, artists, duration_ms, url FROM tracks WHERE id='youtube:v1'").fetchone()
    assert row["name"] == "Open Road" and json.loads(row["artists"]) == ["Kite Theory"] and row["duration_ms"] == 200_000
    assert http.calls[0]["headers"]["Authorization"] == "Bearer AT"
    assert src.status()["quota"]["units_used"] == 2


def test_youtube_find_and_create_with_quota(data_dir, http):
    src = connect_oauth("youtube")
    http.add("GET", "youtube/v3/search", {"items": [{"id": {"videoId": "x1"}}, {"id": {"videoId": "x2"}}]})
    http.add("GET", "youtube/v3/videos?part=snippet%2CcontentDetails&id=x1%2Cx2",
             {"items": [video("x1", "Low Tide (Live in Oslo)", "Someone Else", dur="PT9M"),
                        video("x2", "Low Tide", "Nadia Calder - Topic", dur="PT3M21S")]})
    assert src.find({"title": "Low Tide", "artists": ["Nadia Calder"], "duration_ms": 200_000}) == "x2"
    assert src.quota.used()["searches"] == 1
    http.add("POST", "youtube/v3/playlists", {"id": "PL1"})
    http.add("POST", "youtube/v3/playlistItems", {"id": "item"})
    out = src.create_playlist("Rain", ["x2", "v9"], "d", public=False)
    assert out["url"].endswith("list=PL1") and out["tracks_added"] == 2 and not out["cover_set"]
    body = next(c for c in http.calls if "youtube/v3/playlists" in c["url"])["body"]
    assert body["status"]["privacyStatus"] == "private"
    items = [c for c in http.calls if "playlistItems" in c["url"]]
    assert [c["body"]["snippet"]["resourceId"]["videoId"] for c in items] == ["x2", "v9"]  # order kept


def test_youtube_quota_is_enforced_and_reported(data_dir, http):
    src = connect_oauth("youtube")
    src.quota.add(units=youtube.DAILY_UNITS - 100)
    with pytest.raises(sources.SourceError) as e:
        src.create_playlist("Too big", [f"v{i}" for i in range(10)])
    assert e.value.code == "quota" and "units" in str(e.value)
    src.quota.add(units=-(youtube.DAILY_UNITS - 100))
    http.add("POST", "youtube/v3/playlists", (403, {"error": {"errors": [{"reason": "quotaExceeded"}]}}))
    with pytest.raises(sources.SourceError) as e:
        src.create_playlist("Rain", ["v1"])
    assert e.value.code == "quota" and "midnight Pacific" in str(e.value)


def test_youtube_revoked_refresh_disconnects(data_dir, http):
    src = connect_oauth("youtube")
    tok = src._load_token()
    tok["expires_at"] = 0
    config.save_json(src._token_path(), tok)
    http.add("POST", "oauth2.googleapis.com/token", (400, {"error": "invalid_grant"}))
    with pytest.raises(sources.NotConnected, match="revoked"):
        src.access_token()
    assert not src.connected()


# =================================================================== TIDAL
def tidal_track(tid, title, artist_id, isrc, dur="PT3M20S", version=None):
    return {"id": tid, "type": "tracks", "attributes": {"title": title, "isrc": isrc, "duration": dur,
                                                         **({"version": version} if version else {})},
            "relationships": {"artists": {"data": [{"id": artist_id, "type": "artists"}]}}}


def test_tidal_sync_find_create(data_dir, http):
    src = connect_oauth("tidal", secret=None)
    http.add("GET", "userCollectionTracks/me/relationships/items?page%5Bcursor%5D=C2",
             {"data": [{"id": "300", "type": "tracks"}], "links": {}})
    http.add("GET", "userCollectionTracks/me/relationships/items?countryCode=US",
             {"data": [{"id": "100", "type": "tracks", "meta": {"addedAt": "2026-02-01T00:00:00Z"}},
                       {"id": "200", "type": "tracks"}],
              "links": {"next": "/userCollectionTracks/me/relationships/items?page%5Bcursor%5D=C2"}})
    http.add("GET", "/v2/tracks?countryCode=US&include=artists&filter%5Bid%5D=100%2C200",
             {"data": [tidal_track("100", "Low Tide", "a1", "USAAA0000001"),
                       tidal_track("200", "Open Road", "a2", "USAAA0000002", version="Live")],
              "included": [{"id": "a1", "type": "artists", "attributes": {"name": "Nadia Calder"}},
                           {"id": "a2", "type": "artists", "attributes": {"name": "Kite Theory"}}]})
    http.add("GET", "/v2/tracks?countryCode=US&include=artists&filter%5Bid%5D=300",
             {"data": [tidal_track("300", "Grey Morning", "a1", "USAAA0000003")],
              "included": [{"id": "a1", "type": "artists", "attributes": {"name": "Nadia Calder"}}]})
    con = storage.connect()
    r = src.sync(con)
    assert r["source_songs"] == 3
    row = con.execute("SELECT name, isrc, artists FROM tracks WHERE id='tidal:200'").fetchone()
    assert row["name"] == "Open Road (Live)" and row["isrc"] == "USAAA0000002"
    assert http.calls[0]["headers"]["Accept"] == "application/vnd.api+json"
    http.add("GET", "filter%5Bisrc%5D=USZZZ0000009",
             {"data": [tidal_track("900", "Low Tide", "a1", "USZZZ0000009")],
              "included": [{"id": "a1", "type": "artists", "attributes": {"name": "Nadia Calder"}}]})
    assert src.find({"title": "Low Tide", "artists": ["Nadia Calder"], "isrc": "USZZZ0000009"}) == "900"
    assert src.find({"title": "Low Tide", "artists": ["Nadia Calder"]}) is None  # ISRC-only matching
    http.add("POST", "/v2/playlists?countryCode=US", (201, {"data": {"id": "pl-uuid", "type": "playlists"}}))
    http.add("POST", "/v2/playlists/pl-uuid/relationships/items", (201, {}))
    out = src.create_playlist("Rain", [str(i) for i in range(120)])
    adds = [c for c in http.calls if c["url"].endswith("/relationships/items") and c["method"] == "POST"]
    assert [len(c["body"]["data"]) for c in adds] == [50, 50, 20] and out["url"] == "https://tidal.com/playlist/pl-uuid"
    created = next(c for c in http.calls if c["url"].startswith("https://openapi.tidal.com/v2/playlists?"))
    assert created["body"]["data"]["attributes"]["accessType"] == "UNLISTED"


# =================================================================== Apple
cryptography = pytest.importorskip("cryptography")


def _p8():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    key = ec.generate_private_key(ec.SECP256R1())
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption()).decode()
    return key, pem


def test_apple_developer_token_is_valid_es256(data_dir):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
    key, pem = _p8()
    tok = apple.developer_token("TEAM123456", "KEY1234567", pem, now=1_800_000_000)
    h, p, sig = tok.split(".")
    pad = lambda s: base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
    assert json.loads(pad(h)) == {"alg": "ES256", "kid": "KEY1234567"}
    claims = json.loads(pad(p))
    assert claims["iss"] == "TEAM123456" and claims["exp"] - claims["iat"] <= 15_777_000
    raw = pad(sig)
    der = encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big"))
    key.public_key().verify(der, f"{h}.{p}".encode(), ec.ECDSA(hashes.SHA256()))  # raises if invalid
    with pytest.raises(sources.SourceError, match=".p8"):
        apple.developer_token("TEAM123456", "KEY1234567", "not a key")


def _apple_ready():
    _, pem = _p8()
    sources.save_settings_for("apple", {"enabled": True, "team_id": "TEAM123456", "key_id": "KEY1234567",
                                        "storefront": "us"})
    keystore.set_key(apple.KEY_ID, pem, apple.API)
    keystore.set_key(apple.USER_TOKEN_ID, "user-token-abcdefghijklmnopqrstuvwxyz", apple.API)
    return sources.get("apple", sleep=lambda s: None)


def test_apple_flag_sync_find_create(data_dir, http):
    assert not sources.get("apple").configured()  # feature flag off by default
    src = _apple_ready()
    assert src.connected()
    http.add("GET", "/v1/me/library/songs?limit=100", {"data": [{"id": "i.AAA", "attributes": {
        "name": "Low Tide", "artistName": "Nadia Calder", "albumName": "Tide EP", "durationInMillis": 200_000,
        "playParams": {"catalogId": "111"}}}], "next": None})
    http.add("GET", "/v1/catalog/us/songs?ids=111",
             {"data": [{"id": "111", "attributes": {"isrc": "USAAA0000001", "url": "https://music.apple.com/us/song/111"}}]})
    con = storage.connect()
    assert src.sync(con)["source_songs"] == 1
    row = con.execute("SELECT isrc, url FROM tracks WHERE id='apple:i.AAA'").fetchone()
    assert row["isrc"] == "USAAA0000001" and row["url"].endswith("/111")
    lib_call = http.calls[0]
    assert lib_call["headers"]["Music-User-Token"].startswith("user-token") and lib_call["headers"]["Authorization"].startswith("Bearer ey")
    http.add("GET", "filter%5Bisrc%5D=USBBB0000002", {"data": [{"id": "222", "attributes": {
        "name": "Open Road", "artistName": "Kite Theory", "isrc": "USBBB0000002"}}]})
    assert src.find({"title": "Open Road", "artists": ["Kite Theory"], "isrc": "USBBB0000002"}) == "songs:222"
    http.add("POST", "/v1/me/library/playlists", (201, {"data": [{"id": "p.XYZ"}]}))
    out = src.create_playlist("Rain", ["i.AAA", "songs:222"], "d")
    body = http.calls[-1]["body"]
    assert body["relationships"]["tracks"]["data"] == [{"id": "i.AAA", "type": "library-songs"},
                                                      {"id": "222", "type": "songs"}]
    assert out["id"] == "p.XYZ" and not out["cover_set"]


# ================================================================= Last.fm
def test_lastfm_loved_tracks(data_dir, http):
    sources.save_settings_for("lastfm", {"username": "someone"})
    keystore.set_key("source:lastfm", "a" * 32, lastfm.API)
    src = sources.get("lastfm", sleep=lambda s: None)
    http.add("GET", "page=1", {"lovedtracks": {"track": [
        {"name": "Low Tide", "artist": {"name": "Nadia Calder"}, "url": "https://www.last.fm/x", "date": {"uts": "1700000000"}}],
        "@attr": {"totalPages": "2", "total": "2"}}})
    http.add("GET", "page=2", {"lovedtracks": {"track": {"name": "Open Road", "artist": {"name": "Kite Theory"}},
                                               "@attr": {"totalPages": "2", "total": "2"}}})
    con = storage.connect()
    assert src.sync(con)["source_songs"] == 2
    assert "method=user.getlovedtracks" in http.calls[0]["url"] and http.calls[0]["follow_redirects"] is False
    http.routes.clear()
    http.add("GET", "page=1", (403, {"error": 10, "message": "Invalid API key"}))
    with pytest.raises(sources.NotConnected):
        src.sync(con)


# =================================================================== local
def _mp3(path, title=None, artist=None, isrc=None, lyrics_text=None):
    frame = b"\xff\xfb\x90\x64" + b"\x00" * 413  # MPEG-1 Layer III, 128 kbps, 44.1 kHz
    path.write_bytes(frame * 40)
    if title:
        from mutagen.easyid3 import EasyID3
        from mutagen.id3 import ID3, USLT
        tags = EasyID3()
        tags["title"], tags["artist"] = title, artist
        if isrc:
            tags["isrc"] = isrc
        tags.save(str(path))
        if lyrics_text:
            id3 = ID3(str(path))
            id3.add(USLT(encoding=3, lang="eng", desc="", text=lyrics_text))
            id3.save(str(path))


def test_local_folder_scan_and_exports(data_dir, tmp_path):
    pytest.importorskip("mutagen")
    music = tmp_path / "Music" / "Sub"
    music.mkdir(parents=True)
    _mp3(music / "anything.mp3", "Low Tide", "Nadia Calder", "USAAA0000001", "line one\nline two")
    _mp3(music / "Kite Theory - Open Road.mp3")      # no tags: file name
    (music / "notes.txt").write_text("ignored")
    sources.save_settings_for("local", {"folder": str(tmp_path / "Music")})
    src = sources.get("local")
    con = storage.connect()
    r = src.sync(con)
    assert r["source_songs"] == 2 and r["lyrics_from_tags"] == 1
    rows = {x["name"]: x for x in con.execute("SELECT * FROM tracks WHERE source='local'")}
    assert rows["Low Tide"]["isrc"] == "USAAA0000001" and rows["Low Tide"]["duration_ms"]
    assert json.loads(rows["Open Road"]["artists"]) == ["Kite Theory"]
    lyr = con.execute("SELECT source, plain FROM lyrics WHERE track_id=?", (rows["Low Tide"]["id"],)).fetchone()
    assert lyr["source"] == "local-tag" and "line two" in lyr["plain"]
    storage.upsert_source_track(con, "lastfm", "q", title="=HYPERLINK(\"http://evil\")", artists=["@x"])
    con.commit()
    ids = [rows["Low Tide"]["id"], "lastfm:q"]
    ents = sources.entries(con, ids)
    text, missing = sources.export_m3u8("Rain", ents, root=str(tmp_path / "Music"))
    assert text.startswith("#EXTM3U") and "\nSub/anything.mp3\n" in text and len(missing) == 1
    assert str(tmp_path) not in text  # paths are relative to the music folder
    csv_text = sources.export_csv(ents)
    assert "line one" not in csv_text and "'=HYPERLINK" in csv_text and "'@x" in csv_text


# ================================================================= web API
def test_sources_api_lists_without_secrets_and_is_owner_only(demo):
    keystore.set_key("source:youtube", "GOCSPX-supersecret", youtube.YouTubeSource.TOKEN_URL)
    app = create_app(lan=True, allowed_hosts={"127.0.0.1:8888", "192.168.1.5:8888"})
    c = owner(app)
    data = c.get("/api/sources").json()
    assert "GOCSPX" not in json.dumps(data)
    ids = {s["id"]: s for s in data["sources"]}
    assert ids["youtube"]["redirect_uri"] == f"{BASE}/callback/youtube"
    assert ids["soundcloud"]["auth"] == "unsupported" and ids["soundcloud"]["unsupported_reason"]
    assert ids["local"]["file_import"] and not ids["lastfm"]["file_import"]
    assert "m3u8" in data["destinations"] and "csv" in data["destinations"]
    phone = TestClient(app, base_url="http://192.168.1.5:8888", client=("192.168.1.20", 1))
    phone.post("/api/pair", json={"code": app.state.security.current_code()})
    ph = hd(phone, "http://192.168.1.5:8888")
    for method, path, body in (("PUT", "/api/sources/youtube", {"client_id": "abcdefghij"}),
                               ("POST", "/api/sources/youtube/connect", {}),
                               ("POST", "/api/sources/spotify/disconnect", {}),
                               ("GET", "/api/sources/apple/developer-token", None)):
        r = phone.request(method, path, json=body, headers=ph)
        assert r.status_code == 403 and r.json()["code"] == "owner_only", path


def test_source_settings_validation(demo, tmp_path):
    c = owner(create_app())
    h = hd(c)
    assert c.put("/api/sources/local", json={"folder": "relative/path"}, headers=h).status_code == 400
    assert c.put("/api/sources/local", json={"folder": str(tmp_path / "nope")}, headers=h).status_code == 400
    assert c.put("/api/sources/local", json={"folder": str(tmp_path)}, headers=h).status_code == 200
    assert c.put("/api/sources/lastfm", json={"api_key": "short"}, headers=h).status_code == 400
    assert c.put("/api/sources/apple", json={"team_id": "bad"}, headers=h).status_code == 400
    bad = c.put("/api/sources/apple", json={"private_key": "garbage"}, headers=h)
    assert bad.status_code == 400 and bad.json()["code"] == "bad_key"
    assert c.put("/api/sources/nope", json={}, headers=h).status_code == 404
    r = c.put("/api/sources/lastfm", json={"api_key": "b" * 32, "username": "someone"}, headers=h)
    assert r.status_code == 200 and r.json()["saved_secrets"] == ["api_key"] and "b" * 32 not in r.text


def test_oauth_connect_and_callback(demo, http):
    app = create_app()
    c = owner(app)
    h = hd(c)
    c.put("/api/sources/tidal", json={"client_id": "tidal-client-123"}, headers=h)
    url = c.post("/api/sources/tidal/connect", headers=h).json()["url"]
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
    assert url.startswith("https://login.tidal.com/authorize") and q["redirect_uri"] == [f"{BASE}/callback/tidal"]
    http.add("POST", "auth.tidal.com/v1/oauth2/token", {"access_token": "AT", "refresh_token": "RT", "expires_in": 3600})
    assert c.get(f"/callback/youtube?code=x&state={q['state'][0]}").status_code == 400  # wrong source for the state
    url = c.post("/api/sources/tidal/connect", headers=h).json()["url"]
    st = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["state"][0]
    r = c.get(f"/callback/tidal?code=abc&state={st}")
    assert r.status_code == 200 and "Signed in to TIDAL" in r.text
    assert sources.get("tidal").connected()
    assert c.get(f"/callback/tidal?code=abc&state={st}").status_code == 400  # single use
    tokens = (config.data_dir() / "tokens" / "tidal.json").read_text()
    assert "AT" in tokens and "AT" not in c.get("/api/sources").text


def test_hosted_redirect_uris_use_base_url(demo, http):
    from undertone.web import hosted
    cfg = hosted.merged({"base_url": "https://music.example.com", "cf_team": "team", "cf_aud": "a" * 64,
                         "allowed_emails": ["me@example.com"]})
    app = create_app(hosted=cfg)
    assert app.state.redirect_for("youtube") == "https://music.example.com/callback/youtube"
    assert app.state.redirect_for("tidal") == "https://music.example.com/callback/tidal"
    assert app.state.redirect_for("spotify") == "https://music.example.com/callback"
    c = TestClient(app, base_url="https://music.example.com", client=("127.0.0.1", 1))
    assert c.get("/api/sources").status_code == 403  # Access JWT still required
    assert owner(create_app(port=9001), "http://127.0.0.1:9001").get("/api/sources").json()["sources"][1][
        "redirect_uri"] == "http://127.0.0.1:9001/callback/youtube"


def test_match_create_and_export_endpoints(demo, http, monkeypatch):
    con = storage.connect()
    tid = con.execute("SELECT id FROM tracks LIMIT 1").fetchone()[0]
    title = con.execute("SELECT name FROM tracks WHERE id=?", (tid,)).fetchone()[0]
    con.close()
    connect_oauth("youtube")
    app = create_app()
    c = owner(app)
    h = hd(c)
    http.add("GET", "youtube/v3/search", {"items": [{"id": {"videoId": "yt1"}}]})
    con = storage.connect()
    row = con.execute("SELECT artists, duration_ms FROM tracks WHERE id=?", (tid,)).fetchone()
    con.close()
    http.add("GET", "youtube/v3/videos?part=snippet%2CcontentDetails&id=yt1",
             {"items": [{"id": "yt1", "snippet": {"title": title, "channelTitle": json.loads(row["artists"])[0] + " - Topic"},
                         "contentDetails": {"duration": f"PT{row['duration_ms'] // 1000}S"}}]})
    r = c.post("/api/playlists/match", json={"destination": "youtube", "track_ids": [tid, "youtube:missing"]}, headers=h)
    res = r.json()
    assert r.status_code == 200 and res["matched"][0]["target"] == "yt1" and res["matched"][0]["method"] == "search"
    assert res["unmatched"][0]["id"] == "youtube:missing" and res["quota"]["fits"]
    again = c.post("/api/playlists/match", json={"destination": "youtube", "track_ids": [tid]}, headers=h).json()
    assert again["matched"][0]["method"] == "cache"
    http.add("POST", "youtube/v3/playlists", {"id": "PLX"})
    http.add("POST", "youtube/v3/playlistItems", {"id": "i"})
    out = c.post("/api/playlists", json={"name": "Rain", "track_ids": [tid], "destination": "youtube"}, headers=h).json()
    assert out["destination"] == "youtube" and out["url"].endswith("PLX")
    hist = c.get("/api/playlists").json()["playlists"][0]
    assert hist["destination"] == "youtube"
    ex = c.post("/api/playlists/export", json={"format": "csv", "name": "Rain / ../x", "track_ids": [tid]}, headers=h)
    assert ex.status_code == 200 and ex.headers["content-type"].startswith("text/csv")
    assert "attachment" in ex.headers["content-disposition"] and "/" not in ex.headers["content-disposition"].split("''")[1]
    assert title in ex.text
    m3u = c.post("/api/playlists/export", json={"format": "m3u8", "track_ids": [tid]}, headers=h)
    assert m3u.headers["x-undertone-missing"] == "1"  # no local file for a demo song
    assert c.post("/api/playlists", json={"name": "x", "track_ids": [tid], "destination": "lastfm"}, headers=h).status_code == 400


def test_apple_connect_page_is_flagged_and_isolated(demo, monkeypatch):
    app = create_app()
    c = owner(app)
    assert c.get("/connect/apple").status_code == 404
    sources.save_settings_for("apple", {"enabled": True})
    assert c.get("/connect/apple").status_code == 400  # needs the one-time nonce from Settings
    monkeypatch.setattr(apple.AppleSource, "dev_token", lambda self: "DEV.TOKEN.X")
    page = c.get("/connect/apple?nonce=" + "n" * 24)
    csp = page.headers["content-security-policy"]
    assert page.status_code == 200 and "js-cdn.music.apple.com" in csp
    assert csp.startswith("sandbox allow-scripts allow-popups;") and "allow-same-origin" not in csp
    assert "content='DEV.TOKEN.X'" in page.text and "/static/" not in page.text  # all inline, nothing fetched from us
    assert page.headers["cross-origin-opener-policy"] == "unsafe-none"
    assert c.get("/").headers["cross-origin-opener-policy"] == "same-origin-allow-popups"
    assert "js-cdn.music.apple.com" not in c.get("/").headers["content-security-policy"]
    assert TestClient(app, base_url=BASE, client=("127.0.0.1", 2)).get("/connect/apple").status_code == 404


def test_sync_job_runs_every_connected_source(demo, http, tmp_path):
    from undertone import jobs
    sources.save_settings_for("lastfm", {"username": "someone"})
    keystore.set_key("source:lastfm", "a" * 32, lastfm.API)
    http.add("GET", "audioscrobbler", {"lovedtracks": {"track": [{"name": "New One", "artist": {"name": "Band"}}],
                                                       "@attr": {"totalPages": "1"}}})
    mgr = jobs.JobManager()
    j = mgr.start("sync", {})
    mgr.wait(j["id"], 20)
    done = mgr.get(j["id"])
    assert done["status"] == "done" and done["result"]["sources"]["lastfm"]["new"] == 1
