"""Music source registry and cross-platform resolution.

Supported: Spotify, YouTube Music (official Data API v3), TIDAL (API v2), Apple Music (MusicKit, feature
flag), Last.fm (read-only) and a local music folder (offline, M3U8/CSV export; song list files from transfer
tools can be imported there too).
Documented as unsupported: SoundCloud (API keys only for Artist Pro subscribers).
"""
from __future__ import annotations

import time

from undertone import match, storage
from undertone.sources.base import MusicSource, NotConnected, SourceError, SourceSpec, save_settings_for, settings_for
from undertone.storage import jl

from undertone.sources.apple import AppleSource
from undertone.sources.lastfm import LastfmSource
from undertone.sources.local import LocalSource, export_csv, export_m3u8
from undertone.sources.spotify_source import SpotifySource
from undertone.sources.tidal import TidalSource
from undertone.sources.youtube import YouTubeSource
from undertone.sources import transfer  # noqa: F401  (song list files: import + transfer CSV export)

__all__ = ["SPECS", "CLASSES", "UNSUPPORTED", "get", "public_list", "resolve", "entries", "MusicSource",
           "SourceError", "NotConnected", "export_csv", "export_m3u8", "settings_for", "save_settings_for"]

CLASSES: dict[str, type[MusicSource]] = {c.spec.id: c for c in
                                         (SpotifySource, YouTubeSource, AppleSource, TidalSource, LastfmSource,
                                          LocalSource)}
UNSUPPORTED = {s.id: s for s in [
    SourceSpec("soundcloud", "SoundCloud", "unsupported", docs_url="https://developers.soundcloud.com",
               unsupported_reason="SoundCloud only issues API credentials to Artist Pro subscribers."),
]}
SPECS = {**{k: c.spec for k, c in CLASSES.items()}, **UNSUPPORTED}
DESTINATIONS = [k for k, c in CLASSES.items() if c.spec.create] + ["m3u8", "csv", "transfer"]


def get(sid: str, redirect_uri: str = "", **kw) -> MusicSource:
    if sid not in CLASSES:
        raise SourceError(f"unknown or unsupported music source '{sid}'", code="not_found")
    return CLASSES[sid](redirect_uri=redirect_uri, **kw)


def public_list(con, redirect_for, owner: bool = True) -> list[dict]:
    """Specs + status for the UI. ``redirect_for(sid)`` gives this server's OAuth redirect URI. No secrets;
    non-owners (paired phones) don't see local folder paths."""
    counts = storage.counts_by_source(con)
    out = []
    for sid, spec in SPECS.items():
        item = spec.public()
        if sid in CLASSES:
            src = get(sid, redirect_for(sid))
            try:
                st = src.status()
            except Exception:
                st = {"connected": False}
            item.update(st)
            item["configured"] = src.configured()
            s = settings_for(sid)
            item["settings"] = {k: s.get(k) for k in ("client_id", "username", "folder", "team_id", "key_id",
                                                      "storefront", "country", "music_only", "enabled") if k in s}
            if not owner:
                item["settings"].pop("folder", None)
                item.pop("folder", None)
            item["redirect_uri"] = redirect_for(sid) if spec.auth == "oauth" else None
            item["songs"] = counts.get(sid, 0)
        out.append(item)
    return out


# ------------------------------------------------------------- resolution
def _members(con, track_id: str) -> list:
    row = con.execute("SELECT group_id FROM tracks WHERE id=?", (track_id,)).fetchone()
    if not row:
        return []
    return con.execute("SELECT * FROM tracks WHERE group_id=? OR id=?", (row["group_id"] or track_id, track_id)).fetchall()


def _repr(row) -> dict:
    return {"title": row["name"], "artists": jl(row["artists"], []), "duration_ms": row["duration_ms"],
            "isrc": row["isrc"]}


def music_root() -> str | None:
    return (settings_for("local").get("folder") or "").strip() or None


def entries(con, track_ids: list[str]) -> list[dict]:
    """Display/export info per track, with every platform it's on (no lyrics)."""
    from undertone import catalog
    out = []
    for tid in track_ids:
        d = catalog.detail(con, tid)
        if not d:
            continue
        mem = _members(con, tid)
        path = next((m["path"] for m in mem if m["source"] == "local" and m["path"]), None)
        isrc = next((m["isrc"] for m in mem if m["isrc"]), None)
        out.append({"id": tid, "title": d["title"], "artists": d["artists"], "album": d.get("album"),
                    "duration_ms": d["duration_ms"], "isrc": isrc, "languages": d.get("languages"),
                    "moods": d.get("moods"), "path": path,
                    "sources": [{"source": m["source"], "source_id": m["source_id"], "url": m["url"]} for m in mem]})
    return out


NEGATIVE_TTL = 30 * 24 * 3600


def resolve(con, track_ids: list[str], destination: str, src: MusicSource | None = None, search: bool = True,
            max_search: int | None = None, retry_unmatched: bool = False) -> dict:
    """Map setlist songs to ``destination`` ids: same song already on that platform, cached match, or search."""
    matched, unmatched, searched = [], [], 0
    for tid in track_ids:
        mem = _members(con, tid)
        if not mem:
            unmatched.append({"id": tid, "reason": "unknown"})
            continue
        primary = next((m for m in mem if m["id"] == tid), mem[0])
        info = {"id": tid, "title": primary["name"], "artists": jl(primary["artists"], [])}
        own = next((m for m in mem if (m["source"] or "spotify") == destination
                    and match.versions(m["name"] or "") == match.versions(primary["name"] or "")), None)
        if own:
            matched.append(dict(info, target=own["source_id"], method="library"))
            continue
        cached = con.execute("SELECT target_id, matched_at FROM source_links WHERE track_id=? AND destination=?",
                             (tid, destination)).fetchone()
        if cached and not cached["target_id"] and (retry_unmatched or
                                                   time.time() - (cached["matched_at"] or 0) > NEGATIVE_TTL):
            cached = None  # "not found" answers expire (30 days) or are retried on request
        if cached:
            if cached["target_id"]:
                matched.append(dict(info, target=cached["target_id"], method="cache"))
            else:
                unmatched.append(dict(info, reason="not_found"))
            continue
        if not (search and src and src.spec.search) or (max_search is not None and searched >= max_search):
            unmatched.append(dict(info, reason="not_searched"))
            continue
        best = None
        for m in sorted(mem, key=lambda r: (r["isrc"] is None,)):  # ISRC first
            try:
                best = src.find(_repr(m))
            except SourceError as e:
                if e.code == "quota":
                    unmatched.append(dict(info, reason="quota"))
                    best = "__quota__"
                    break
                raise
            searched += 1
            if best:
                break
        if best == "__quota__":
            continue
        con.execute("INSERT OR REPLACE INTO source_links(track_id, destination, target_id, method, matched_at) "
                    "VALUES(?,?,?,?,?)", (tid, destination, best, "search", time.time()))
        con.commit()
        if best:
            matched.append(dict(info, target=best, method="search"))
        else:
            unmatched.append(dict(info, reason="not_found"))
    return {"destination": destination, "matched": matched, "unmatched": unmatched, "searched": searched}
