"""YouTube Music through the official YouTube Data API v3 (not the unofficial ytmusicapi).

- Sign-in: Google OAuth 2.0 authorization code + PKCE with the user's own OAuth client
  (Google Cloud Console). Google still expects the client secret at the token endpoint
  for Desktop and Web clients, so the owner can save it (stored in the keystore).
- Library: liked videos (``videos.list?myRating=like``), optionally only the Music category.
  The API stops paging liked videos at 1,000 items.
- Playlists: ``playlists.insert`` + ``playlistItems.insert``. No custom playlist covers in the API.
- Quota (developers.google.com/youtube/v3/determine_quota_cost, checked 2026-12): 10,000 units/day per
  Google Cloud project, resetting at midnight Pacific. list = 1 unit, playlist create = 50, each added item = 50.
  ``search.list`` has its own bucket: 100 calls/day at 1 each, not taken from the 10,000 units.
  Every HTTP attempt (including retries and failures) is counted locally, so a playlist that wouldn't fit
  is refused up front.
"""
from __future__ import annotations

import datetime as dt
import time

from undertone import art, config, match
from undertone.sources.base import OAuthSource, SourceError, SourceSpec, iso_duration_ms

API = "https://www.googleapis.com/youtube/v3"
DAILY_UNITS = 10_000
DAILY_SEARCHES = 100
COST = {"list": 1, "insert": 50}

SPEC = SourceSpec(
    "youtube", "YouTube Music", "oauth", library=True, create=True, cover=False, search=True,
    docs_url="https://console.cloud.google.com/apis/library/youtube.googleapis.com",
    note="Official YouTube Data API v3 with your own Google Cloud OAuth client. Daily quota: about 190 songs "
         "added per day; 100 searches per day for matching.")


def _pacific_day() -> str:
    # Quota resets at midnight Pacific time; UTC-8 is close enough for bookkeeping.
    return (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=8)).strftime("%Y-%m-%d")


class Quota:
    def __init__(self):
        self.path = config.data_dir() / "youtube-quota.json"

    def _load(self):
        d = config.load_json(self.path, {}) or {}
        return d if d.get("day") == _pacific_day() else {"day": _pacific_day(), "units": 0, "searches": 0}

    def used(self) -> dict:
        return self._load()

    def add(self, units=0, searches=0):
        d = self._load()
        d["units"] += units
        d["searches"] += searches
        config.save_json(self.path, d, private=True)


class YouTubeSource(OAuthSource):
    spec = SPEC
    AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
    TOKEN_URL = "https://oauth2.googleapis.com/token"
    REVOKE_URL = "https://oauth2.googleapis.com/revoke"
    SCOPES = "https://www.googleapis.com/auth/youtube.readonly"   # reading only, until you create a playlist
    WRITE_SCOPE = "https://www.googleapis.com/auth/youtube"
    EXTRA_AUTH = {"access_type": "offline", "prompt": "consent", "include_granted_scopes": "true"}

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.quota = Quota()

    def status(self) -> dict:
        q = self.quota.used()
        return {"connected": self.connected(), "music_only": self.settings.get("music_only", True),
                "can_create": self.can_write(),
                "quota": {"units_used": q["units"], "units_daily": DAILY_UNITS,
                          "searches_used": q["searches"], "searches_daily": DAILY_SEARCHES}}

    def raise_for(self, r):
        reason = ""
        try:
            errs = ((r.json() or {}).get("error") or {}).get("errors") or []
            reason = errs[0].get("reason", "") if errs else ""
        except ValueError:
            pass
        if r.status == 403 and reason in ("quotaExceeded", "dailyLimitExceeded", "rateLimitExceeded"):
            raise SourceError("YouTube API daily quota is used up for your Google Cloud project; it resets at "
                              "midnight Pacific time", r.status, "quota")
        if r.status == 403 and reason in ("youtubeSignupRequired", "channelNotFound"):
            raise SourceError("this Google account has no YouTube channel yet; open YouTube once and create one",
                              r.status, "no_channel")
        if r.status == 403:
            raise SourceError("YouTube refused the request (403); check that the YouTube Data API is enabled for "
                              "your OAuth client's project", r.status, "forbidden")
        raise SourceError(f"YouTube returned an error ({r.status})", r.status)

    def _call(self, method, path, units, **kw):
        return self.api(method, f"{API}/{path}", on_attempt=lambda: self.quota.add(units=units), **kw)

    # ------------------------------------------------------------- library
    def sync(self, con, full=False, progress=None, cancel=None):
        from undertone import storage
        music_only = self.settings.get("music_only", True)
        params = {"part": "snippet,contentDetails", "myRating": "like", "maxResults": 50}
        seen, new, page_token, total = set(), 0, None, None
        known = {r["id"] for r in con.execute("SELECT id FROM tracks WHERE source='youtube' AND liked=1")}
        while True:
            if cancel and cancel.is_set():
                break
            p = dict(params, **({"pageToken": page_token} if page_token else {}))
            data = self._call("GET", "videos", COST["list"], params=p) or {}
            total = (data.get("pageInfo") or {}).get("totalResults", total)
            for v in data.get("items", []):
                sn = v.get("snippet") or {}
                if music_only and sn.get("categoryId") != "10":
                    continue
                artist, title = match.split_video_title(sn.get("title", ""), sn.get("channelTitle", ""))
                tid = storage.upsert_source_track(
                    con, "youtube", v["id"], title=match.full_clean_title(title) or title, artists=[artist],
                    duration_ms=iso_duration_ms((v.get("contentDetails") or {}).get("duration")),
                    url=f"https://music.youtube.com/watch?v={v['id']}", added_at=sn.get("publishedAt"),
                    art=art.youtube_art(sn))
                if tid not in known:
                    new += 1
                seen.add(tid)
            con.commit()
            if progress:
                progress(len(seen), total or len(seen))
            page_token = data.get("nextPageToken")
            if not page_token:
                break
        gone = storage.unlike_missing(con, "youtube", seen) if (full and not (cancel and cancel.is_set())) else 0
        con.commit()
        return {"new": new, "unliked": gone, "source_songs": len(seen)}

    # ------------------------------------------------------------ matching
    def find(self, track: dict) -> str | None:
        q = self.quota.used()
        if q["searches"] >= DAILY_SEARCHES:
            raise SourceError("YouTube search allowance for today (100 searches) is used up; it resets at midnight "
                              "Pacific time", 403, "quota")
        artist = match.clean_artist((track.get("artists") or [""])[0])
        query = f"{artist} {match.full_clean_title(track.get('title') or '')}".strip()
        data = self.api("GET", f"{API}/search", params={"part": "snippet", "type": "video", "videoCategoryId": "10",
                                                        "q": query, "maxResults": 5},
                        on_attempt=lambda: self.quota.add(searches=1)) or {}
        ids = [it["id"]["videoId"] for it in data.get("items", []) if (it.get("id") or {}).get("videoId")]
        if not ids:
            return None
        details = self._call("GET", "videos", COST["list"], params={"part": "snippet,contentDetails",
                                                                     "id": ",".join(ids)}) or {}
        cands = []
        for v in details.get("items", []):
            sn = v.get("snippet") or {}
            a, t = match.split_video_title(sn.get("title", ""), sn.get("channelTitle", ""))
            cands.append({"id": v["id"], "title": t, "artists": [a],
                          "duration_ms": iso_duration_ms((v.get("contentDetails") or {}).get("duration"))})
        hit = match.best(track, cands)
        return hit["id"] if hit else None

    ART_RESERVE = 500  # the backfill never spends the last units of the day (keep them for playlists)

    def fetch_art(self, rows):
        """videos.list?id= (50 per call, 1 unit each); stops before the daily quota runs low."""
        if DAILY_UNITS - self.quota.used()["units"] < self.ART_RESERVE + COST["list"]:
            raise SourceError("YouTube API quota for today is nearly used up; covers continue after it resets",
                              403, "quota")
        ids = {r["source_id"]: r["id"] for r in rows if r["source_id"]}
        if not ids:
            return {}
        data = self._call("GET", "videos", COST["list"], params={"part": "snippet", "id": ",".join(ids),
                                                                  "maxResults": 50}) or {}
        out = {}
        for v in data.get("items", []):
            if v.get("id") in ids:
                big, small = art.youtube_art(v.get("snippet") or {})
                if big:
                    out[ids[v["id"]]] = (big, small)
        return out

    def quota_estimate(self, n_tracks: int, n_search: int) -> dict:
        q = self.quota.used()
        # searches use their own bucket; each search is followed by one videos.list (1 unit)
        units = COST["insert"] * (1 + n_tracks) + COST["list"] * n_search
        return {"units_needed": units, "units_left": max(0, DAILY_UNITS - q["units"]),
                "searches_needed": n_search, "searches_left": max(0, DAILY_SEARCHES - q["searches"]),
                "fits": units <= DAILY_UNITS - q["units"] and n_search <= DAILY_SEARCHES - q["searches"]}

    # ------------------------------------------------------------ playlists
    def can_write(self) -> bool:
        return self.WRITE_SCOPE in self.granted_scopes()

    def create_playlist(self, name, target_ids, description="", public=False, cover_jpeg_b64=None):
        if not self.can_write():
            raise SourceError("allow Undertone to create YouTube playlists first (Settings > Music sources > "
                              "YouTube Music > Allow creating playlists)", 403, "needs_write_scope")
        est = self.quota_estimate(len(target_ids), 0)
        if not est["fits"]:
            raise SourceError(f"this playlist needs about {est['units_needed']} YouTube API units but only "
                              f"{est['units_left']} are left today (resets at midnight Pacific). Make it shorter or "
                              f"try tomorrow.", 403, "quota")
        pl = self._call("POST", "playlists", COST["insert"], params={"part": "snippet,status"}, json_body={
            "snippet": {"title": name[:150], "description": (description or "")[:5000]},
            "status": {"privacyStatus": "public" if public else "private"}}) or {}
        pid = pl.get("id")
        if not pid:
            raise SourceError("YouTube didn't return the new playlist")
        added, failed = 0, []
        for vid in target_ids:
            try:
                self._call("POST", "playlistItems", COST["insert"], params={"part": "snippet"}, json_body={
                    "snippet": {"playlistId": pid, "resourceId": {"kind": "youtube#video", "videoId": vid}}})
                added += 1
            except SourceError as e:
                if e.code == "quota":
                    failed.extend(target_ids[target_ids.index(vid):])
                    break
                failed.append(vid)
            time.sleep(0)  # cooperative; inserts are sequential by design (ordering)
        out = {"id": pid, "url": f"https://music.youtube.com/playlist?list={pid}", "tracks_added": added,
               "public": bool(public), "cover_set": False}
        if failed:
            out["warning"] = f"{len(failed)} songs could not be added (quota or unavailable videos)."
        return out
