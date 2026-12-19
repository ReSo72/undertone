"""Song lists in the formats playlist-transfer tools use (TuneMyMusic, Soundiiz, FreeYourMusic, Exportify...).

- ``parse_list``: a CSV/TSV export, or plain "Artist - Title" lines, into rows ``{title, artists, album, isrc,
  duration_ms, playlist}``. Column names are matched loosely; nothing is fetched from the network.
- ``import_rows``: store those rows as library songs (under the local source), e.g. songs exported from a
  music service Undertone can't read directly. A new import replaces the songs of the previous one.
- ``export_transfer_csv``: a playlist as "Track name, Artist name, Album, Playlist name, Type, ISRC", which
  those tools import into most other music services. Lyrics are never exported.
"""
from __future__ import annotations

import csv
import hashlib
import io
import re

from undertone.sources.base import SourceError

MAX_ROWS = 20_000
MAX_BYTES = 4 * 1024 * 1024

_COLS = {
    "title": ("track name", "track title", "track", "title", "song", "song name", "song title", "name"),
    "artists": ("artist name(s)", "artist names", "artist name", "artists", "artist", "artist(s)", "performer",
                "performers"),
    "album": ("album name", "album title", "album", "release"),
    "isrc": ("isrc", "isrc code"),
    "duration": ("duration (ms)", "duration_ms", "track duration (ms)", "duration", "duration_seconds",
                 "duration (s)", "length", "time"),
    "playlist": ("playlist name", "playlist", "playlist title"),
}
_ISRC = re.compile(r"^[A-Z]{2}[A-Z0-9]{3}\d{7}$")


def _norm_head(h: str) -> str:
    return re.sub(r"\s+", " ", (h or "").replace("\ufeff", "").strip().lower())


def _duration_ms(v: str, header: str) -> int | None:
    v = (v or "").strip()
    if not v:
        return None
    m = re.fullmatch(r"(?:(\d+):)?(\d{1,2}):(\d{2})", v)
    if m:
        h, mi, se = int(m.group(1) or 0), int(m.group(2)), int(m.group(3))
        return ((h * 60 + mi) * 60 + se) * 1000
    try:
        x = float(v)
    except ValueError:
        return None
    if x <= 0:
        return None
    if "ms" in header or x > 20_000:  # milliseconds
        return int(x)
    return int(x * 1000)


def _split_artists(v: str) -> list[str]:
    parts = re.split(r"\s*[;|]\s*", (v or "").strip())
    return [p for p in (x.strip() for x in parts) if p][:10]


def parse_list(text: str) -> list[dict]:
    try:
        return _parse_list(text)
    except csv.Error:  # e.g. a field over the csv module's size limit, or a broken quote
        raise SourceError("that file isn't a readable song list (a field is too long or the CSV is broken)",
                          code="bad_value") from None


def _parse_list(text: str) -> list[dict]:
    if not isinstance(text, str):
        raise SourceError("upload a CSV or text file", code="bad_value")
    if len(text.encode("utf-8", "ignore")) > MAX_BYTES:
        raise SourceError("that file is too large (4 MB at most)", code="bad_value")
    text = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    lines = [ln for ln in text.split("\n") if ln.strip()]
    if not lines:
        raise SourceError("the file is empty", code="bad_value")
    first = lines[0]
    delim = "\t" if first.count("\t") > max(first.count(","), first.count(";")) else \
        ";" if first.count(";") > first.count(",") else ","
    head = [_norm_head(h) for h in next(csv.reader([first], delimiter=delim))]
    cols = {}
    for key, names in _COLS.items():
        for n in names:
            if n in head:
                cols[key] = head.index(n)
                break
    rows = []
    if "title" in cols:
        reader = csv.reader(io.StringIO("\n".join(lines[1:])), delimiter=delim)
        for rec in reader:
            if len(rows) >= MAX_ROWS:
                break
            get = lambda k: rec[cols[k]].strip() if k in cols and cols[k] < len(rec) else ""
            title = get("title")
            if not title:
                continue
            isrc = re.sub(r"[\s-]", "", get("isrc")).upper()
            rows.append({"title": title[:500], "artists": _split_artists(get("artists")), "album": get("album")[:500],
                         "isrc": isrc if _ISRC.match(isrc) else None,
                         "duration_ms": _duration_ms(get("duration"), head[cols["duration"]] if "duration" in cols else ""),
                         "playlist": get("playlist")[:200] or None})
    else:  # plain text: "Artist - Title" per line
        for ln in lines[:MAX_ROWS]:
            m = re.match(r"^\s*(?:\d+[.)]\s+)?(.+?)\s+[-–—]\s+(.+?)\s*$", ln)
            if m:
                rows.append({"title": m.group(2)[:500], "artists": _split_artists(m.group(1)), "album": "",
                             "isrc": None, "duration_ms": None, "playlist": None})
    if not rows:
        raise SourceError("no songs found: use a CSV with a track/title column, or 'Artist - Title' lines",
                          code="bad_value")
    return rows


def row_id(row: dict) -> str:
    key = (row.get("isrc") or "") + "|" + "|".join([", ".join(row.get("artists") or []), row.get("title") or "",
                                                     row.get("album") or ""]).lower()
    return "f-" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]


def import_rows(con, source: str, rows: list[dict], url_for=None) -> dict:
    """Make ``rows`` the imported songs of ``source``: upsert them as liked songs, and unlike the songs of an
    earlier import (ids "f-...") that this file no longer has. Returns {imported, new, removed}."""
    from undertone import storage
    known = {r["id"] for r in con.execute("SELECT id FROM tracks WHERE source=? AND liked=1", (source,))}
    seen, new = set(), 0
    for row in rows:
        tid = storage.upsert_source_track(con, source, row_id(row), title=row["title"], artists=row["artists"] or [""],
                                          album=row.get("album") or "", duration_ms=row.get("duration_ms"),
                                          isrc=row.get("isrc"), url=url_for(row) if url_for else None)
        if tid not in seen:
            new += tid not in known
            seen.add(tid)
    old = [r["id"] for r in con.execute("SELECT id FROM tracks WHERE source=? AND liked=1 AND source_id LIKE 'f-%'",
                                        (source,)) if r["id"] not in seen]
    con.executemany("UPDATE tracks SET liked=0 WHERE id=?", [(i,) for i in old])
    con.commit()
    return {"imported": len(seen), "new": new, "removed": len(old)}


def export_transfer_csv(entries: list[dict], playlist_name: str = "") -> str:
    from undertone.sources.local import _csv_safe
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Track name", "Artist name", "Album", "Playlist name", "Type", "ISRC"])
    for e in entries:
        row = [e.get("title") or "", ", ".join(a for a in e.get("artists") or [] if a), e.get("album") or "",
               playlist_name or "", "Playlist", e.get("isrc") or ""]
        w.writerow([_csv_safe(c) for c in row])
    return buf.getvalue()
