"""Spotify as a music source: wraps the existing spotify module (token.json, /callback)."""
from __future__ import annotations

import urllib.parse

from undertone import config, match, spotify
from undertone.sources.base import MusicSource, NotConnected, SourceError, SourceSpec

SPEC = SourceSpec(
    "spotify", "Spotify", "oauth", library=True, create=True, cover=True, search=True,
    docs_url="https://developer.spotify.com/dashboard",
    note="Your own Spotify app (Client ID, PKCE). Personal tier: the app owner needs Premium; up to 5 extra users.")


class SpotifySource(MusicSource):
    spec = SPEC

    def configured(self) -> bool:
        return bool(config.client_id())

    def connected(self) -> bool:
        return spotify.logged_in()

    def status(self) -> dict:
        return {"connected": self.connected(), "scopes_ok": "ugc-image-upload" in spotify.granted_scopes()}

    def disconnect(self):
        spotify.logout()

    def _sp(self):
        try:
            return spotify.Spotify(sleep=self.sleep)
        except spotify.NotLoggedIn as e:
            raise NotConnected(str(e))

    def sync(self, con, full=False, progress=None, cancel=None):
        try:
            return spotify.sync(con, full=full, progress=progress, cancel=cancel, sp=self._sp())
        except spotify.NotLoggedIn as e:
            raise NotConnected(str(e))
        except spotify.SpotifyError as e:
            raise SourceError(str(e), e.status)

    def find(self, track: dict) -> str | None:
        sp = self._sp()
        queries = []
        if track.get("isrc"):
            queries.append(f"isrc:{track['isrc']}")
        artist = (track.get("artists") or [""])[0]
        queries.append(f'track:"{match.full_clean_title(track.get("title") or "")}" artist:"{match.clean_artist(artist)}"')
        for q in queries:
            st, body, _ = sp.get("/search?" + urllib.parse.urlencode({"q": q, "type": "track", "limit": 5}))
            if st != 200 or not isinstance(body, dict):
                continue
            cands = [{"id": t["id"], "title": t.get("name"), "artists": [a["name"] for a in t.get("artists", [])],
                      "duration_ms": t.get("duration_ms"), "isrc": (t.get("external_ids") or {}).get("isrc")}
                     for t in (body.get("tracks") or {}).get("items", []) if t and t.get("id")]
            hit = match.best(track, cands)
            if hit:
                return hit["id"]
        return None

    ART_BATCH = 50

    def fetch_art(self, rows):
        """GET /tracks?ids= (50 per call; 429 Retry-After is honoured by spotify.Spotify). Apps that may not
        use the batch endpoint fall back to one pass over Liked Songs (also 50 per call)."""
        from undertone import art
        ids = [r["source_id"] or r["id"] for r in rows]
        by_sid = {r["source_id"] or r["id"]: r["id"] for r in rows}
        sp = self._sp()
        found = {}
        if not getattr(self, "_batch_refused", False):
            st, body, _ = sp.get("/tracks?ids=" + ",".join(urllib.parse.quote(i, safe="") for i in ids))
            if st == 200 and isinstance(body, dict):
                for t in body.get("tracks") or []:
                    if t and t.get("id") in by_sid:
                        found[t["id"]] = art.spotify_art(t)
            elif st in (400, 403, 404):
                self._batch_refused = True
            else:
                raise SourceError(f"Spotify returned an error ({st})", st)
        if getattr(self, "_batch_refused", False):
            if not hasattr(self, "_liked_art"):
                self._liked_art = self._read_liked_art(sp)
            found = {i: self._liked_art[i] for i in ids if i in self._liked_art}
        return {by_sid[i]: a for i, a in found.items() if a and a[0]}

    @staticmethod
    def _read_liked_art(sp) -> dict:
        from undertone import art
        out, url = {}, "/me/tracks?limit=50"
        while url:
            st, page, _ = sp.get(url)
            if st != 200 or not isinstance(page, dict):
                raise SourceError(f"reading Liked Songs failed ({st})", st)
            for it in page.get("items", []):
                t = it.get("track") or it.get("item") or {}
                if t.get("id"):
                    out[t["id"]] = art.spotify_art(t)
            url = page.get("next")
            if url and not str(url).startswith(spotify.API + "/"):
                url = None  # paging links must stay on Spotify's API (the token is attached to them)
        return out

    def create_playlist(self, name, target_ids, description="", public=False, cover_jpeg_b64=None):
        try:
            r = spotify.create_playlist(name, target_ids, description, public=public, cover_jpeg_b64=cover_jpeg_b64,
                                        sp=self._sp())
        except spotify.NotLoggedIn as e:
            raise NotConnected(str(e))
        except spotify.SpotifyError as e:
            raise SourceError(str(e), e.status)
        r["id"] = r.get("playlist_id")
        return r
