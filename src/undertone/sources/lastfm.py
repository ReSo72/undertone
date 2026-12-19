"""Last.fm loved tracks as a read-only library source (API key + username, no sign-in)."""
from __future__ import annotations

import hashlib
import urllib.parse

from undertone import art, keystore, net
from undertone.sources.base import MusicSource, NotConnected, SourceError, SourceSpec

API = "https://ws.audioscrobbler.com/2.0/"
KEY_ID = "source:lastfm"

SPEC = SourceSpec(
    "lastfm", "Last.fm", "api_key", library=True,
    docs_url="https://www.last.fm/api/account/create",
    note="Read-only: imports your loved tracks with an API key and your username. Last.fm has no durations or "
         "ISRCs, so lyrics matching is by title and artist.")


class LastfmSource(MusicSource):
    spec = SPEC

    def username(self) -> str:
        return (self.settings.get("username") or "").strip()

    def configured(self) -> bool:
        return bool(self.username() and keystore.has_key(KEY_ID, API))

    def connected(self) -> bool:
        return self.configured()

    def status(self) -> dict:
        return {"connected": self.connected(), "username": self.username() or None}

    def disconnect(self):
        keystore.delete_key(KEY_ID)

    def forget_credentials(self):
        from undertone.sources.base import save_settings_for
        keystore.delete_key(KEY_ID)
        save_settings_for("lastfm", {"username": ""})

    def _page(self, page: int) -> dict:
        key = keystore.get_key(KEY_ID, API)
        if not key or not self.username():
            raise NotConnected("save your Last.fm API key and username first")
        q = urllib.parse.urlencode({"method": "user.getlovedtracks", "user": self.username(), "api_key": key,
                                    "format": "json", "limit": 200, "page": page})
        for attempt in range(4):
            r = net.request("GET", f"{API}?{q}", timeout=30, follow_redirects=False)
            if r.status in (429, 500, 502, 503) or r.status == 0:
                self.sleep(2 ** attempt)
                continue
            break
        try:
            data = r.json() or {}
        except ValueError:
            data = {}
        if r.status != 200 or "error" in data:
            code = data.get("error")
            if code in (10, 26):
                raise NotConnected("Last.fm rejected the API key", r.status)
            if code == 6:
                raise SourceError("Last.fm doesn't know that username", r.status, "not_found")
            raise SourceError(f"Last.fm returned an error ({r.status})", r.status)
        return data.get("lovedtracks") or {}

    ART_BATCH = 100_000  # one pass over the loved tracks covers every song

    @staticmethod
    def _sid(artist: str, title: str) -> str:
        return hashlib.sha1(f"{artist}|{title}".lower().encode()).hexdigest()[:16]

    def fetch_art(self, rows):
        """Last.fm has no batch lookup by id: read the loved tracks again (200 per page)."""
        want = {r["source_id"]: r["id"] for r in rows if r["source_id"]}
        out, page, pages = {}, 1, 1
        while page <= pages and len(out) < len(want):
            data = self._page(page)
            pages = int((data.get("@attr") or {}).get("totalPages") or 1)
            tracks = data.get("track") or []
            for t in [tracks] if isinstance(tracks, dict) else tracks:
                sid = self._sid((t.get("artist") or {}).get("name", ""), t.get("name", ""))
                if sid in want:
                    big, small = art.lastfm_art(t.get("image"))
                    if big:
                        out[want[sid]] = (big, small)
            page += 1
        return out

    def sync(self, con, full=False, progress=None, cancel=None):
        from undertone import storage
        known = {r["id"] for r in con.execute("SELECT id FROM tracks WHERE source='lastfm' AND liked=1")}
        page, pages, seen, new = 1, 1, set(), 0
        while page <= pages:
            if cancel and cancel.is_set():
                break
            data = self._page(page)
            attr = data.get("@attr") or {}
            pages = int(attr.get("totalPages") or 1)
            tracks = data.get("track") or []
            if isinstance(tracks, dict):
                tracks = [tracks]
            for t in tracks:
                artist = (t.get("artist") or {}).get("name", "")
                title = t.get("name", "")
                sid = hashlib.sha1(f"{artist}|{title}".lower().encode()).hexdigest()[:16]
                date = (t.get("date") or {}).get("uts")
                import datetime as dt
                added = dt.datetime.fromtimestamp(int(date), dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if date else None
                tid = storage.upsert_source_track(con, "lastfm", sid, title=title, artists=[artist], url=t.get("url"),
                                                  added_at=added, art=art.lastfm_art(t.get("image")))
                new += tid not in known
                seen.add(tid)
            con.commit()
            if progress:
                progress(len(seen), int(attr.get("total") or len(seen)))
            page += 1
        gone = storage.unlike_missing(con, "lastfm", seen) if (full and not (cancel and cancel.is_set())) else 0
        con.commit()
        return {"new": new, "unliked": gone, "source_songs": len(seen)}
