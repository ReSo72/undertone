import base64
import time

import pytest

from undertone import config, spotify, storage


def login(scope="user-library-read playlist-modify-private ugc-image-upload", expires_in=3600):
    config.save_json(config.token_path(), {"access_token": "AT", "refresh_token": "RT", "scope": scope,
                                           "expires_at": time.time() + expires_in}, private=True)
    config.update_settings({"client_id": "c" * 32})


def track(i):
    return {"track": {"id": f"{i:022d}", "uri": f"spotify:track:{i:022d}", "name": f"Song {i}",
                      "artists": [{"name": "Band"}], "album": {"name": "LP"}, "duration_ms": 1000 * i,
                      "external_ids": {"isrc": f"X{i}"}}, "added_at": "2026-01-01T00:00:00Z"}


def test_auth_url_is_pkce():
    url, verifier, state = spotify.auth_url("abc")
    assert "code_challenge_method=S256" in url and "client_id=abc" in url and verifier not in url
    assert "redirect_uri=http%3A%2F%2F127.0.0.1%3A8888%2Fcallback" in url and state in url


def test_sync_pages_incremental_and_full(data_dir, http):
    login()
    http.add("GET", "/me/tracks?limit=50", {"items": [track(1), track(2)], "next": "https://api.spotify.com/v1/me/tracks?page=2", "total": 3})
    http.add("GET", "page=2", {"items": [track(3), {"track": {"id": None}}], "next": None, "total": 3})
    con = storage.connect()
    r = spotify.sync(con, sp=spotify.Spotify(sleep=lambda s: None))
    assert r == {"new": 3, "unliked": 0, "liked_songs": 3}
    assert http.calls[0]["headers"]["Authorization"] == "Bearer AT"
    # incremental: first page all known -> stop without fetching page 2
    http.calls.clear()
    r = spotify.sync(con, sp=spotify.Spotify(sleep=lambda s: None))
    assert r["new"] == 0 and len(http.calls) == 1
    # full sync notices un-likes
    http.routes.clear()
    http.add("GET", "/me/tracks?limit=50", {"items": [track(1)], "next": None, "total": 1})
    r = spotify.sync(con, full=True, sp=spotify.Spotify(sleep=lambda s: None))
    assert r["unliked"] == 2 and r["liked_songs"] == 1


def test_refresh_and_rate_limit(data_dir, http):
    login(expires_in=-10)
    http.add("POST", "accounts.spotify.com/api/token", {"access_token": "NEW", "expires_in": 3600})
    http.add("GET", "/me", (429, {}, {"Retry-After": "3"}), {"id": "me", "display_name": "Me"})
    slept = []
    sp = spotify.Spotify(sleep=slept.append)
    assert sp.me()["display_name"] == "Me"
    assert slept == [3]
    assert http.calls[1]["headers"]["Authorization"] == "Bearer NEW"
    tok = config.load_json(config.token_path())
    assert tok["refresh_token"] == "RT" and tok["access_token"] == "NEW"


def test_create_playlist_chunks_private_and_cover(data_dir, http):
    login()
    http.add("POST", "/me/playlists", (201, {"id": "PL", "public": True, "external_urls": {"spotify": "https://open.spotify.com/playlist/PL"}}))
    http.add("POST", "/playlists/PL/items", (201, {"snapshot_id": "s"}))
    http.add("PUT", "/playlists/PL/images", (202, b""))
    http.add("PUT", "/playlists/PL", (200, b""))
    http.add("GET", "/playlists/PL?fields=public", {"public": False})
    ids = [f"{i:022d}" for i in range(230)]
    jpeg = base64.b64encode(b"\xff\xd8fakejpeg").decode()
    r = spotify.create_playlist("Name", ids, "desc", public=False, cover_jpeg_b64=jpeg, sp=spotify.Spotify(sleep=lambda s: None))
    adds = [c for c in http.calls if c["url"].endswith("/items")]
    assert [len(c["body"]["uris"]) for c in adds] == [100, 100, 30]
    assert r["public"] is False and r["cover_set"] and r["tracks_added"] == 230
    img = next(c for c in http.calls if c["url"].endswith("/images"))
    assert img["headers"]["Content-Type"] == "image/jpeg" and img["raw"] == jpeg.encode()


def test_cover_needs_scope_and_403_hint(data_dir, http):
    login(scope="playlist-modify-private")
    http.add("POST", "/me/playlists", (201, {"id": "PL", "public": False}))
    http.add("POST", "/playlists/PL/items", (201, {}))
    r = spotify.create_playlist("N", ["a" * 22], cover_jpeg_b64="abc", sp=spotify.Spotify(sleep=lambda s: None))
    assert not r["cover_set"] and "sign in again" in r["cover_error"]
    http.routes.clear()
    http.add("POST", "/me/playlists", (403, {"error": "forbidden"}))
    with pytest.raises(spotify.SpotifyError, match="Premium"):
        spotify.create_playlist("N", ["a" * 22], sp=spotify.Spotify(sleep=lambda s: None))


def test_not_logged_in(data_dir):
    with pytest.raises(spotify.NotLoggedIn):
        spotify.Spotify()


def test_parse_track_ids():
    s = "spotify:track:4uLU6hMCjMI75M1A2tKUQC https://open.spotify.com/track/1301WleyT98MSxVHPZCA6M?si=x, 4uLU6hMCjMI75M1A2tKUQC junk"
    assert spotify.parse_track_ids(s) == ["4uLU6hMCjMI75M1A2tKUQC", "1301WleyT98MSxVHPZCA6M"]


def test_unfollow_uses_library_endpoint_with_fallback(data_dir, http):
    login()
    http.add("DELETE", "/me/library?uris=spotify%3Aplaylist%3APL1", (200, b""))
    assert spotify.unfollow_playlist("PL1", sp=spotify.Spotify(sleep=lambda s: None))
    assert http.calls[-1]["url"].endswith("/me/library?uris=spotify%3Aplaylist%3APL1")
    http.add("DELETE", "/me/library?uris=spotify%3Aplaylist%3APL2", (404, {}))
    http.add("DELETE", "/playlists/PL2/followers", (200, b""))
    assert spotify.unfollow_playlist("PL2", sp=spotify.Spotify(sleep=lambda s: None))
