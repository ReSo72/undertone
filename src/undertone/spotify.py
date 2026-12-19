"""Spotify Web API: PKCE sign-in, Liked Songs sync, playlist creation.

Uses the user's *own* Spotify app Client ID (no client secret; PKCE).
"""
from __future__ import annotations

import base64
import hashlib
import re
import secrets
import time
import urllib.parse

from undertone import config, net, storage

API = "https://api.spotify.com/v1"
AUTH_URL = "https://accounts.spotify.com/authorize"
TOKEN_URL = "https://accounts.spotify.com/api/token"
SCOPES = "user-library-read playlist-modify-private playlist-modify-public ugc-image-upload"


class SpotifyError(Exception):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


class NotLoggedIn(SpotifyError):
    pass


def pkce_pair():
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(64)).rstrip(b"=").decode()
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def auth_url(client_id: str, redirect_uri: str = config.REDIRECT_URI):
    """Return (url, verifier, state)."""
    verifier, challenge = pkce_pair()
    state = secrets.token_urlsafe(16)
    url = AUTH_URL + "?" + urllib.parse.urlencode({
        "client_id": client_id, "response_type": "code", "redirect_uri": redirect_uri,
        "code_challenge_method": "S256", "code_challenge": challenge,
        "scope": SCOPES, "state": state,
    })
    return url, verifier, state


def _store_token(tok: dict):
    tok["expires_at"] = time.time() + tok.get("expires_in", 3600) - 60
    config.save_json(config.token_path(), tok, private=True)


def exchange_code(client_id: str, code: str, verifier: str, redirect_uri: str = config.REDIRECT_URI) -> dict:
    r = net.request("POST", TOKEN_URL, form={
        "grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri,
        "client_id": client_id, "code_verifier": verifier,
    })
    if r.status != 200:
        raise SpotifyError(f"token exchange failed ({r.status})", r.status)
    tok = r.json()
    _store_token(tok)
    return tok


def logged_in() -> bool:
    return config.token_path().exists()


def granted_scopes() -> set[str]:
    tok = config.load_json(config.token_path(), {}) or {}
    return set((tok.get("scope") or "").split())


def logout():
    try:
        config.token_path().unlink()
    except FileNotFoundError:
        pass


def handle_revoked():
    """Spotify says our refresh token is no longer valid (the user disconnected the app): forget the
    token, and delete all Spotify-derived data if the user opted in (Spotify asks for deletion soon
    after access is revoked)."""
    logout()
    if config.load_settings().get("spotify", {}).get("auto_delete_on_revoke"):
        con = storage.connect()
        try:
            storage.delete_spotify_data(con)
        finally:
            con.close()


class Spotify:
    def __init__(self, sleep=time.sleep, log=None):
        self.tok = config.load_json(config.token_path())
        if not self.tok:
            raise NotLoggedIn("not signed in to Spotify")
        self.sleep = sleep
        self.log = log or (lambda msg: None)

    def _token(self):
        if time.time() >= self.tok.get("expires_at", 0):
            r = net.request("POST", TOKEN_URL, form={
                "grant_type": "refresh_token", "refresh_token": self.tok["refresh_token"],
                "client_id": config.client_id(),
            })
            if r.status == 400 and "invalid_grant" in r.text():
                handle_revoked()
                raise NotLoggedIn("Spotify access was revoked; sign in again", r.status)
            if r.status != 200:
                raise NotLoggedIn(f"Spotify session expired ({r.status}); sign in again", r.status)
            new = r.json()
            new.setdefault("refresh_token", self.tok["refresh_token"])
            new.setdefault("scope", self.tok.get("scope", ""))
            _store_token(new)
            self.tok = new
        return self.tok["access_token"]

    def call(self, method, path, data=None, raw: bytes | None = None, content_type=None):
        url = path if path.startswith("http") else API + path
        r = None
        for attempt in range(6):
            headers = {"Authorization": f"Bearer {self._token()}"}
            if raw is not None:
                headers["Content-Type"] = content_type or "application/octet-stream"
                r = net.request(method, url, headers=headers, data=raw)
            else:
                r = net.request(method, url, headers=headers, json_body=data)
            if r.status == 429:
                try:
                    wait = int(r.header("Retry-After", 2 ** attempt))
                except ValueError:
                    wait = 2 ** attempt
                self.log(f"rate limited, waiting {wait}s")
                self.sleep(min(wait, 60))
                continue
            if r.status == 401 and attempt == 0:
                self.tok["expires_at"] = 0
                continue
            if r.status >= 500 or r.status == 0:
                self.sleep(min(2 ** attempt, 30))
                continue
            break
        try:
            body = r.json()
        except ValueError:
            body = r.text()
        return r.status, body, r.headers

    def get(self, path):
        return self.call("GET", path)

    def me(self) -> dict:
        st, me, _ = self.get("/me")
        if st != 200:
            raise SpotifyError(f"/me returned {st}", st)
        return me


def sync(con, full: bool = False, progress=None, cancel=None, sp: Spotify | None = None) -> dict:
    """Pull Liked Songs into the cache. Incremental unless ``full``."""
    sp = sp or Spotify()
    known = {r["id"] for r in con.execute("SELECT id FROM tracks WHERE liked=1 AND COALESCE(source,'spotify')='spotify'")}
    url, seen, new, total = "/me/tracks?limit=50", set(), 0, None
    while url:
        if cancel and cancel.is_set():
            break
        st, page, _ = sp.get(url)
        if st != 200:
            raise SpotifyError(f"reading Liked Songs failed ({st})", st)
        total = page.get("total", total)
        items = page.get("items", [])
        for it in items:
            t = it.get("track") or it.get("item") or {}
            if not t.get("id"):
                continue  # local files / unavailable
            seen.add(t["id"])
            if t["id"] not in known:
                new += 1
            storage.upsert_track(con, t, it.get("added_at"))
        con.commit()
        if progress:
            progress(len(seen), total or len(seen))
        url = page.get("next")
        if not full and known and items and all(
                (it.get("track") or it.get("item") or {}).get("id") in known for it in items):
            break
    gone = 0
    if full and not (cancel and cancel.is_set()):
        gone_ids = known - seen
        con.executemany("UPDATE tracks SET liked=0 WHERE id=?", [(g,) for g in gone_ids])
        gone = len(gone_ids)
    con.commit()
    total_cached = con.execute("SELECT COUNT(*) FROM tracks WHERE liked=1").fetchone()[0]
    return {"new": new, "unliked": gone, "liked_songs": total_cached}


_ID = re.compile(r"(?:spotify:track:|open\.spotify\.com/track/)?([A-Za-z0-9]{22})")


def parse_track_ids(src: str) -> list[str]:
    ids: list[str] = []
    for tok in re.split(r"[\s,]+", src or ""):
        m = _ID.search(tok.strip())
        if m and m.group(1) not in ids:
            ids.append(m.group(1))
    return ids


def create_playlist(name: str, track_ids: list[str], description: str = "", public: bool = False,
                    cover_jpeg_b64: str | None = None, sp: Spotify | None = None) -> dict:
    if not track_ids:
        raise SpotifyError("no tracks given")
    sp = sp or Spotify()
    st, pl, _ = sp.call("POST", "/me/playlists", {
        "name": name[:100], "description": (description or "")[:300], "public": bool(public),
    })
    if st not in (200, 201):
        hint = " (check the app's User Management allowlist and that the app owner has Premium)" if st == 403 else ""
        raise SpotifyError(f"creating the playlist failed ({st}){hint}", st)
    uris = [f"spotify:track:{i}" for i in track_ids]
    for i in range(0, len(uris), 100):
        st, r, _ = sp.call("POST", f"/playlists/{pl['id']}/items", {"uris": uris[i:i + 100]})
        if st not in (200, 201):
            raise SpotifyError(f"adding tracks failed ({st})", st)
    url = (pl.get("external_urls") or {}).get("spotify", f"https://open.spotify.com/playlist/{pl['id']}")
    public_now = pl.get("public")
    if not public and public_now:
        sp.call("PUT", f"/playlists/{pl['id']}", {"public": False})
        st, chk, _ = sp.get(f"/playlists/{pl['id']}?fields=public")
        public_now = chk.get("public") if isinstance(chk, dict) else public_now
    cover_set = False
    cover_error = None
    if cover_jpeg_b64:
        if "ugc-image-upload" not in granted_scopes():
            cover_error = "sign in again to allow cover uploads"
        else:
            st, _, _ = sp.call("PUT", f"/playlists/{pl['id']}/images", raw=cover_jpeg_b64.encode(),
                               content_type="image/jpeg")
            cover_set = st in (200, 202)
            if not cover_set:
                cover_error = f"cover upload failed ({st})"
    out = {"playlist_id": pl["id"], "url": url, "tracks_added": len(uris), "public": public_now,
           "cover_set": cover_set}
    if cover_error:
        out["cover_error"] = cover_error
    if not public and public_now:
        out["warning"] = ("Spotify ignored the private setting. To hide it, open the playlist in Spotify, "
                          "tap the menu and choose 'Remove from profile'.")
    return out


def unfollow_playlist(playlist_id: str, sp: Spotify | None = None) -> bool:
    """'Deleting' a playlist on Spotify means unfollowing it."""
    sp = sp or Spotify()
    # Since Feb 2026: DELETE /me/library?uris=spotify:playlist:<id> (the /followers endpoint was removed).
    uri = urllib.parse.quote(f"spotify:playlist:{playlist_id}", safe="")
    st, _, _ = sp.call("DELETE", f"/me/library?uris={uri}")
    if st in (200, 204):
        return True
    st, _, _ = sp.call("DELETE", f"/playlists/{playlist_id}/followers")  # older API deployments
    return st in (200, 204)
