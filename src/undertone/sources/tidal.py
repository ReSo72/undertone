"""TIDAL through the official TIDAL API v2 (JSON:API) with OAuth 2.0 + PKCE.

Your own app from developer.tidal.com (THIRD_PARTY access tier). Scopes used:
collection.read, playlists.read, playlists.write, user.read.
- Library: ``GET /v2/userCollectionTracks/me/relationships/items`` (cursor paging via links.next),
  track details and artists via ``GET /v2/tracks?filter[id]=...&include=artists`` (20 per call).
- Matching: by ISRC (``GET /v2/tracks?filter[isrc]=...``); TIDAL has no free-text match here.
- Playlists: ``POST /v2/playlists`` then ``POST /v2/playlists/{id}/relationships/items`` (50 per call).
- Covers: third-party apps can't upload artwork (needs an internal-only scope), so none.
"""
from __future__ import annotations

import urllib.parse

from undertone import art, match
from undertone.sources.base import OAuthSource, SourceError, SourceSpec, iso_duration_ms

API = "https://openapi.tidal.com/v2"
JSONAPI = {"Accept": "application/vnd.api+json", "Content-Type": "application/vnd.api+json"}

SPEC = SourceSpec(
    "tidal", "TIDAL", "oauth", library=True, create=True, cover=False, search=True,
    docs_url="https://developer.tidal.com/dashboard",
    note="Your own TIDAL developer app (OAuth with PKCE). Matching uses ISRCs; playlist covers can't be set by "
         "third-party apps.")


class TidalSource(OAuthSource):
    spec = SPEC
    AUTH_URL = "https://login.tidal.com/authorize"
    TOKEN_URL = "https://auth.tidal.com/v1/oauth2/token"
    SCOPES = "collection.read playlists.read playlists.write user.read"

    def country(self) -> str:
        return (self.settings.get("country") or "US").upper()[:2]

    def _get(self, path_or_url, params=None):
        url = path_or_url if path_or_url.startswith("http") else f"{API}{path_or_url}"
        return self.api("GET", url, params=params, headers=JSONAPI) or {}

    def _tracks(self, ids: list[str] | None = None, isrc: str | None = None) -> list[dict]:
        params = {"countryCode": self.country(), "include": "artists"}
        if ids:
            params["filter[id]"] = ",".join(ids)
        if isrc:
            params["filter[isrc]"] = isrc
        data = self._get("/tracks", params)
        artists = {a["id"]: (a.get("attributes") or {}).get("name", "") for a in data.get("included", [])
                   if a.get("type") == "artists"}
        out = []
        for t in data.get("data", []) or []:
            at = t.get("attributes") or {}
            names = [artists.get(r["id"], "") for r in (((t.get("relationships") or {}).get("artists") or {})
                                                         .get("data") or [])]
            title = at.get("title", "")
            if at.get("version"):
                title = f"{title} ({at['version']})"
            out.append({"id": t["id"], "title": title, "artists": [n for n in names if n] or [""],
                        "duration_ms": iso_duration_ms(at.get("duration")), "isrc": at.get("isrc"),
                        "url": f"https://tidal.com/track/{t['id']}"})
        return out

    def sync(self, con, full=False, progress=None, cancel=None):
        from undertone import storage
        known = {r["id"] for r in con.execute("SELECT id FROM tracks WHERE source='tidal' AND liked=1")}
        url = f"{API}/userCollectionTracks/me/relationships/items?" + urllib.parse.urlencode(
            {"countryCode": self.country(), "locale": "en-US"})
        seen, new = set(), 0
        while url:
            if cancel and cancel.is_set():
                break
            page = self._get(url)
            ids = [d["id"] for d in page.get("data", []) if d.get("type") == "tracks"]
            added = {d["id"]: ((d.get("meta") or {}).get("addedAt")) for d in page.get("data", [])}
            for i in range(0, len(ids), 20):
                for t in self._tracks(ids=ids[i:i + 20]):
                    tid = storage.upsert_source_track(con, "tidal", t["id"], title=t["title"], artists=t["artists"],
                                                      duration_ms=t["duration_ms"], isrc=t["isrc"], url=t["url"],
                                                      added_at=added.get(t["id"]))
                    new += tid not in known
                    seen.add(tid)
            con.commit()
            if progress:
                progress(len(seen), len(seen))
            nxt = (page.get("links") or {}).get("next")
            url = (nxt if nxt.startswith("http") else f"{API}{nxt}" if nxt.startswith("/") else
                   f"{API}/userCollectionTracks/me/relationships/items{nxt}") if nxt else None
            if url and not url.startswith(API + "/"):
                url = None  # paging links must stay on TIDAL's API host (the token is attached to them)
        gone = storage.unlike_missing(con, "tidal", seen) if (full and not (cancel and cancel.is_set())) else 0
        con.commit()
        return {"new": new, "unliked": gone, "source_songs": len(seen)}

    ART_BATCH = 20

    def fetch_art(self, rows):
        """Album covers: tracks -> albums (include=albums), then the albums' cover artwork
        (attributes.imageLinks, or include=coverArt -> artworks files on resources.tidal.com)."""
        ids = {r["source_id"]: r["id"] for r in rows if r["source_id"]}
        if not ids:
            return {}
        data = self._get("/tracks", {"countryCode": self.country(), "include": "albums",
                                     "filter[id]": ",".join(ids)})
        albums = {a["id"]: a for a in data.get("included", []) if a.get("type") == "albums" and a.get("id")}
        track_album = {}
        for t in data.get("data", []) or []:
            rel = (((t.get("relationships") or {}).get("albums") or {}).get("data")) or []
            if isinstance(rel, dict):
                rel = [rel]
            if rel and isinstance(rel[0], dict) and t.get("id") in ids:
                track_album[t["id"]] = rel[0].get("id")
        art_by_album = {aid: art.tidal_art(a) for aid, a in albums.items()}
        need = sorted({aid for aid in track_album.values() if aid and not (art_by_album.get(aid) or (None,))[0]})
        for i in range(0, len(need), 20):
            more = self._get("/albums", {"countryCode": self.country(), "include": "coverArt",
                                         "filter[id]": ",".join(need[i:i + 20])})
            artworks = {a["id"]: a for a in more.get("included", []) if a.get("type") == "artworks"}
            for a in more.get("data", []) or []:
                art_by_album[a.get("id")] = art.tidal_art(a, artworks)
        out = {}
        for sid, aid in track_album.items():
            big, small = art_by_album.get(aid) or (None, None)
            if big:
                out[ids[sid]] = (big, small)
        return out

    def find(self, track: dict) -> str | None:
        if not track.get("isrc"):
            return None
        hit = match.best(track, self._tracks(isrc=track["isrc"]))
        return hit["id"] if hit else None

    def create_playlist(self, name, target_ids, description="", public=False, cover_jpeg_b64=None):
        body = {"data": {"type": "playlists", "attributes": {
            "name": name[:250], "description": (description or "")[:500],
            "accessType": "PUBLIC" if public else "UNLISTED"}}}
        pl = self.api("POST", f"{API}/playlists", params={"countryCode": self.country()}, json_body=body,
                      headers=JSONAPI) or {}
        pid = (pl.get("data") or {}).get("id")
        if not pid:
            raise SourceError("TIDAL didn't return the new playlist")
        for i in range(0, len(target_ids), 50):
            self.api("POST", f"{API}/playlists/{pid}/relationships/items", headers=JSONAPI,
                     json_body={"data": [{"type": "tracks", "id": t} for t in target_ids[i:i + 50]]})
        return {"id": pid, "url": f"https://tidal.com/playlist/{pid}", "tracks_added": len(target_ids),
                "public": bool(public), "cover_set": False}
