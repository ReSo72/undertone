"""SQLite cache: tracks, lyrics, analysis, created playlists and jobs.

The schema is a superset of the original single-file tool's, so an existing
``undertone.db`` is upgraded in place (columns are only ever added).
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
import time

from undertone import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS tracks (
    id TEXT PRIMARY KEY,
    uri TEXT, name TEXT, artists TEXT, album TEXT,
    duration_ms INTEGER, explicit INTEGER, popularity INTEGER,
    added_at TEXT, isrc TEXT, liked INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS lyrics (
    track_id TEXT PRIMARY KEY,
    status TEXT,              -- found | instrumental | not_found | error
    source TEXT, plain TEXT, synced INTEGER,
    fetched_at REAL, attempts INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS analysis (
    track_id TEXT PRIMARY KEY,
    languages TEXT,           -- JSON list of ISO-639-1 codes, primary first
    moods TEXT,               -- JSON {mood: 0..3}
    themes TEXT,              -- JSON list of short free-text themes
    summary TEXT,             -- one English sentence on what the song is about
    energy INTEGER,           -- 1..5 musical/lyrical intensity estimate
    basis TEXT,               -- lyrics | knowledge | metadata
    confidence REAL,          -- 0..1
    version INTEGER, analyzed_at REAL
);
CREATE TABLE IF NOT EXISTS playlists (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    spotify_id TEXT, name TEXT, description TEXT, prompt TEXT,
    track_ids TEXT, url TEXT, public INTEGER DEFAULT 0,
    cover_set INTEGER DEFAULT 0, colors TEXT, created_at REAL
);
CREATE TABLE IF NOT EXISTS analysis_failures (
    track_id TEXT PRIMARY KEY, attempts INTEGER DEFAULT 0, last_error TEXT, last_at REAL
);
CREATE TABLE IF NOT EXISTS source_links (
    track_id TEXT, destination TEXT, target_id TEXT, method TEXT, matched_at REAL,
    PRIMARY KEY (track_id, destination)
);
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    kind TEXT, status TEXT, params TEXT,
    progress INTEGER DEFAULT 0, total INTEGER DEFAULT 0,
    message TEXT, error TEXT, result TEXT,
    created_at REAL, updated_at REAL
);
"""

# Columns added after v1 of the CLI: (table, column, type)
MIGRATIONS = [
    ("analysis", "provider", "TEXT"),
    ("analysis", "model", "TEXT"),
    ("analysis", "edited", "INTEGER DEFAULT 0"),
    ("analysis", "attempts", "INTEGER DEFAULT 0"),
    # 1.1: multi-platform
    ("tracks", "source", "TEXT DEFAULT 'spotify'"),
    ("tracks", "source_id", "TEXT"),
    ("tracks", "group_id", "TEXT"),
    ("tracks", "url", "TEXT"),
    ("tracks", "path", "TEXT"),
    ("playlists", "destination", "TEXT DEFAULT 'spotify'"),
    ("tracks", "match_key", "TEXT"),
    # cover art: ~300 px image URL (or local:<file>), an optional ~64 px one, and when a backfill
    # last looked without finding any
    ("tracks", "art_url", "TEXT"),
    ("tracks", "art_small", "TEXT"),
    ("tracks", "art_checked", "REAL"),
    # 1.2: lyrics display (synced LRC text, which record it was, a credit link, records marked wrong)
    ("lyrics", "lrc", "TEXT"),
    ("lyrics", "ref", "TEXT"),
    ("lyrics", "url", "TEXT"),
    ("lyrics", "wrong", "TEXT"),
]

SCHEMA_VERSION = 4  # 4: strict duplicate rule (re-groups once)
SOURCE_PRIORITY = ["spotify", "youtube", "apple", "tidal", "local", "lastfm"]
_init_lock = threading.Lock()
_initialised: set[str] = set()


def _migrate_legacy_db():
    """1.0 named the database moodlist.db: fold its WAL in and rename it once."""
    new, old = config.db_path(), config.legacy_db_path()
    if new.exists() or not old.exists():
        return
    try:
        c = sqlite3.connect(str(old), timeout=30)
        busy = c.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]
        c.close()
        if busy:
            return  # another process (e.g. an old moodlist still running) holds it: rename on a later start
        old.rename(new)
        for suffix in ("-wal", "-shm"):  # keep any WAL/SHM with the database instead of deleting them
            side = old.with_name(old.name + suffix)
            if side.exists():
                side.rename(new.with_name(new.name + suffix))
    except (OSError, sqlite3.Error):
        pass  # leave it; a later start retries


def connect() -> sqlite3.Connection:
    config.ensure_data_dir()
    _migrate_legacy_db()
    path = str(config.db_path())
    con = sqlite3.connect(path, timeout=30, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA busy_timeout=30000")
    with _init_lock:
        if path not in _initialised:
            con.execute("PRAGMA journal_mode=WAL")
            con.executescript(SCHEMA)
            for table, col, typ in MIGRATIONS:
                cols = {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
                if col not in cols:
                    con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
            version = con.execute("PRAGMA user_version").fetchone()[0]
            con.execute("CREATE INDEX IF NOT EXISTS tracks_match ON tracks(match_key)")
            if version < 4:
                regroup_all(con)  # 1.0 had no groups; 1.1.0 grouped too loosely
            con.execute("CREATE INDEX IF NOT EXISTS tracks_group ON tracks(group_id)")
            con.execute("CREATE INDEX IF NOT EXISTS tracks_source ON tracks(source, liked)")
            con.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
            con.commit()
            _initialised.add(path)
    return con


def reset_init_cache():
    """For tests that switch UNDERTONE_DATA between runs."""
    with _init_lock:
        _initialised.clear()


def jl(s, default=None):
    """json.loads tolerant of NULL/garbage."""
    if s is None or s == "":
        return default
    try:
        return json.loads(s)
    except (TypeError, json.JSONDecodeError):
        return default


def _row_ident(r) -> dict:
    return {"title": r["name"] or "", "artists": jl(r["artists"], []), "duration_ms": r["duration_ms"],
            "isrc": r["isrc"]}


def assign_group(con, tid: str) -> str:
    """Put a track in the group of the first existing track that is the same song (match.same_song),
    or in a new group of its own. Never joins a group holding a different ISRC."""
    from undertone import match
    r = con.execute("SELECT id, name, artists, duration_ms, isrc FROM tracks WHERE id=?", (tid,)).fetchone()
    if not r:
        return tid
    me = _row_ident(r)
    key = match.title_key(me["title"], me["artists"])
    isrc = (me["isrc"] or "").upper()
    cands = []
    if isrc:
        cands += con.execute("SELECT id, name, artists, duration_ms, isrc, group_id, added_at FROM tracks "
                             "WHERE UPPER(isrc)=? AND id!=? AND group_id IS NOT NULL", (isrc, tid)).fetchall()
    if key:
        cands += con.execute("SELECT id, name, artists, duration_ms, isrc, group_id, added_at FROM tracks "
                             "WHERE match_key=? AND id!=? AND group_id IS NOT NULL", (key, tid)).fetchall()
    group = None
    for c in sorted(cands, key=lambda c: (c["added_at"] or "", c["id"])):
        if not match.same_song(me, _row_ident(c)):
            continue
        members = con.execute("SELECT isrc FROM tracks WHERE group_id=?", (c["group_id"],)).fetchall()
        if isrc and any(m["isrc"] and m["isrc"].upper() != isrc for m in members):
            continue  # differing ISRCs never merge, even through a third, ISRC-less copy
        group = c["group_id"]
        break
    if not group:
        group = f"{key or ('isrc:' + isrc if isrc else 'id')}#{tid}"
    con.execute("UPDATE tracks SET match_key=?, group_id=? WHERE id=?", (key, group, tid))
    return group


def regroup_all(con):
    """Recompute every group with the strict rule (oldest first). Existing analyses and lyrics stay on
    their tracks; copies that are no longer merged simply become pending for lyrics/analysis again."""
    con.execute("UPDATE tracks SET source=COALESCE(source,'spotify'), source_id=COALESCE(source_id, id)")
    con.execute("UPDATE tracks SET group_id=NULL, match_key=NULL")
    for (tid,) in con.execute("SELECT id FROM tracks ORDER BY COALESCE(added_at,''), id").fetchall():
        assign_group(con, tid)


def upsert_track(con, t: dict, added_at=None):
    """A Spotify track object (the 1.0 shape)."""
    from undertone import art
    artists = [ar["name"] for ar in t.get("artists", [])]
    big, small = art.spotify_art(t)
    con.execute("""INSERT INTO tracks(id,uri,name,artists,album,duration_ms,explicit,popularity,added_at,isrc,liked,
                     source,source_id,group_id,url,art_url,art_small)
        VALUES(?,?,?,?,?,?,?,?,?,?,1,'spotify',?,?,?,?,?)
        ON CONFLICT(id) DO UPDATE SET name=excluded.name, artists=excluded.artists, album=excluded.album,
          duration_ms=excluded.duration_ms, popularity=excluded.popularity, added_at=excluded.added_at, liked=1,
          source='spotify', source_id=excluded.source_id, url=excluded.url,
          art_url=COALESCE(excluded.art_url, tracks.art_url),
          art_small=CASE WHEN excluded.art_url IS NULL THEN tracks.art_small ELSE excluded.art_small END""",
                (t["id"], t.get("uri"), t.get("name"), json.dumps(artists, ensure_ascii=False),
                 (t.get("album") or {}).get("name"), t.get("duration_ms"), int(bool(t.get("explicit"))),
                 t.get("popularity"), added_at, (t.get("external_ids") or {}).get("isrc"),
                 t["id"], None, f"https://open.spotify.com/track/{t['id']}", big, small))
    assign_group(con, t["id"])


_SAFE_ID = re.compile(r"[^A-Za-z0-9._-]")


def source_track_id(source: str, source_id: str) -> str:
    return f"{source}:{_SAFE_ID.sub('_', str(source_id))[:100]}"


def upsert_source_track(con, source: str, source_id: str, *, title: str, artists: list, album: str = "",
                        duration_ms: int | None = None, isrc: str | None = None, url: str | None = None,
                        uri: str | None = None, added_at: str | None = None, path: str | None = None,
                        explicit: bool = False, art: tuple | None = None) -> str:
    """Any non-Spotify platform (or a local file). Returns the internal track id.
    ``art``: (big, small) cover URLs from ``undertone.art``; unknown art keeps what was stored."""
    from undertone import art as art_mod
    tid = source_track_id(source, source_id)
    big, small = (tuple(art or ()) + (None, None))[:2]
    big = big if art_mod.valid_ref(big) else None
    small = small if big and art_mod.valid_ref(small) else None
    cap = lambda v: (v or "")[:500]  # tags and API fields are capped
    title, album = cap(title), cap(album)
    artists = [cap(a) for a in artists if a][:10]
    con.execute("""INSERT INTO tracks(id,uri,name,artists,album,duration_ms,explicit,popularity,added_at,isrc,liked,
                     source,source_id,group_id,url,path,art_url,art_small)
        VALUES(?,?,?,?,?,?,?,NULL,?,?,1,?,?,?,?,?,?,?)
        ON CONFLICT(id) DO UPDATE SET name=excluded.name, artists=excluded.artists, album=excluded.album,
          duration_ms=excluded.duration_ms, added_at=COALESCE(excluded.added_at, tracks.added_at), liked=1,
          isrc=COALESCE(excluded.isrc, tracks.isrc), url=excluded.url, path=excluded.path,
          art_url=COALESCE(excluded.art_url, tracks.art_url),
          art_small=CASE WHEN excluded.art_url IS NULL THEN tracks.art_small ELSE excluded.art_small END""",
                (tid, uri, title, json.dumps([a for a in artists if a], ensure_ascii=False), album or None,
                 duration_ms, int(bool(explicit)), added_at, (isrc or "").upper() or None, source, str(source_id),
                 None, url if (url or "").startswith("https://") else None, path, big, small))
    assign_group(con, tid)
    return tid


def set_art(con, tid: str, big: str | None, small: str | None = None):
    """Store a track's cover (validated); no art just records that we looked (for the backfill)."""
    from undertone import art
    if big and art.valid_ref(big):
        con.execute("UPDATE tracks SET art_url=?, art_small=?, art_checked=? WHERE id=?",
                    (big, small if art.valid_ref(small) else None, time.time(), tid))
    else:
        con.execute("UPDATE tracks SET art_checked=? WHERE id=?", (time.time(), tid))


def art_pending(con, source: str | None = None, retry_after: float = 30 * 24 * 3600) -> list:
    """Liked tracks without a cover that no backfill looked at recently."""
    sql = ("SELECT id, COALESCE(source,'spotify') AS source, source_id, path FROM tracks WHERE liked=1 "
           "AND art_url IS NULL AND (art_checked IS NULL OR art_checked < ?)")
    args: list = [time.time() - retry_after]
    if source:
        sql += " AND COALESCE(source,'spotify')=?"
        args.append(source)
    return con.execute(sql + " ORDER BY added_at DESC", args).fetchall()


def art_counts(con) -> dict:
    r = con.execute("SELECT COUNT(*), SUM(art_url IS NOT NULL) FROM tracks WHERE liked=1").fetchone()
    return {"tracks": r[0] or 0, "with_art": r[1] or 0}


def unlike_missing(con, source: str, seen_ids: set[str]):
    """After a full sync of ``source``: hide what's no longer liked there."""
    rows = con.execute("SELECT id FROM tracks WHERE source=? AND liked=1", (source,)).fetchall()
    gone = [r["id"] for r in rows if r["id"] not in seen_ids]
    con.executemany("UPDATE tracks SET liked=0 WHERE id=?", [(g,) for g in gone])
    return len(gone)


def counts_by_source(con) -> dict:
    return dict(con.execute("SELECT COALESCE(source,'spotify'), COUNT(*) FROM tracks WHERE liked=1 GROUP BY 1").fetchall())


def save_lyrics(con, track_id, status, source, plain, synced=0, lrc=None, ref=None, url=None):
    """``lrc``: time-synced lyrics (LRC text) when the source has them; ``ref``: which record they came from
    (e.g. ``lrclib:123``), so "wrong lyrics" can skip it; ``url``: a credit link to the source.
    Records marked wrong (``wrong``) survive a new save."""
    synced = 1 if lrc else int(bool(synced))
    con.execute("""INSERT INTO lyrics(track_id,status,source,plain,synced,fetched_at,attempts,lrc,ref,url)
                   VALUES(?,?,?,?,?,?,1,?,?,?)
                   ON CONFLICT(track_id) DO UPDATE SET status=excluded.status, source=excluded.source,
                     plain=excluded.plain, synced=excluded.synced, fetched_at=excluded.fetched_at,
                     attempts=lyrics.attempts+1, lrc=excluded.lrc, ref=excluded.ref, url=excluded.url""",
                (track_id, status, source, plain, synced, time.time(), lrc, ref,
                 url if (url or "").startswith("https://") else None))


def wrong_lyrics(con, track_id) -> list[str]:
    row = con.execute("SELECT wrong FROM lyrics WHERE track_id=?", (track_id,)).fetchone()
    return jl(row["wrong"], []) if row else []


def mark_lyrics_wrong(con, track_id) -> list[str]:
    """Remember the current lyrics record as wrong for this song; returns every record marked so far."""
    row = con.execute("SELECT ref, source, wrong FROM lyrics WHERE track_id=?", (track_id,)).fetchone()
    if not row:
        return []
    wrong = jl(row["wrong"], []) or []
    key = row["ref"] or row["source"]
    if key and key not in wrong:
        wrong.append(key)
    con.execute("UPDATE lyrics SET wrong=? WHERE track_id=?", (json.dumps(wrong[-50:]), track_id))
    return wrong


_LYRIC_RANK = {"found": 0, "instrumental": 1, "not_found": 2, "error": 3, "not_fetched": 4}


def counts(con) -> dict:
    """Coverage per *song*: a song liked on several platforms (or also a local file) counts once."""
    rows = con.execute("""SELECT COALESCE(t.group_id, t.id) AS g, COALESCE(t.source,'spotify') AS source,
                                 COALESCE(l.status,'not_fetched') AS ls, an.basis, an.languages,
                                 an.track_id IS NOT NULL AS analysed
                            FROM tracks t LEFT JOIN lyrics l ON l.track_id=t.id
                            LEFT JOIN analysis an ON an.track_id=t.id WHERE t.liked=1""").fetchall()
    groups: dict[str, dict] = {}
    for r in rows:
        g = groups.setdefault(r["g"], {"ls": "not_fetched", "basis": None, "lang": None, "sources": set()})
        g["sources"].add(r["source"])
        if _LYRIC_RANK.get(r["ls"], 9) < _LYRIC_RANK.get(g["ls"], 9):
            g["ls"] = r["ls"]
        if r["analysed"] and not g["basis"]:
            g["basis"] = r["basis"]
            g["lang"] = (jl(r["languages"], []) or [None])[0]
    lstat: dict[str, int] = {}
    by_basis: dict[str, int] = {}
    langs: dict[str, int] = {}
    for g in groups.values():
        lstat[g["ls"]] = lstat.get(g["ls"], 0) + 1
        if g["basis"]:
            by_basis[g["basis"]] = by_basis.get(g["basis"], 0) + 1
        if g["lang"]:
            langs[g["lang"]] = langs.get(g["lang"], 0) + 1
    total = len(groups)
    analyzed = sum(by_basis.values())
    q = lambda sql: con.execute(sql).fetchone()[0]
    failed = q("SELECT COUNT(*) FROM analysis_failures f JOIN tracks t ON t.id=f.track_id "
               "LEFT JOIN analysis an ON an.track_id=f.track_id WHERE t.liked=1 AND an.track_id IS NULL "
               "AND f.attempts>=3")
    return {
        "liked_songs": total, "lyrics": lstat, "analyzed": analyzed, "unanalyzed": total - analyzed,
        "basis": by_basis, "primary_languages": dict(sorted(langs.items(), key=lambda kv: -kv[1])),
        "playlists": q("SELECT COUNT(*) FROM playlists"), "analysis_gave_up": failed,
        "by_source": counts_by_source(con),
        "duplicates": sum(1 for g in groups.values() if len(g["sources"]) > 1),
    }


def delete_source_data(con, source: str) -> int:
    """Remove one platform's tracks and what is keyed to them (lyrics, analysis, match cache)."""
    ids = [r["id"] for r in con.execute("SELECT id FROM tracks WHERE COALESCE(source,'spotify')=?", (source,))]
    # Lyrics and analysis shared with a copy on another platform move to that copy instead of disappearing.
    for tid in ids:
        g = con.execute("SELECT group_id FROM tracks WHERE id=?", (tid,)).fetchone()
        heir = con.execute("SELECT id FROM tracks WHERE group_id=? AND COALESCE(source,'spotify')!=? ORDER BY id LIMIT 1",
                           (g["group_id"], source)).fetchone() if g and g["group_id"] else None
        if not heir:
            continue
        for table in ("analysis", "lyrics"):
            if not con.execute(f"SELECT 1 FROM {table} WHERE track_id=?", (heir["id"],)).fetchone():
                con.execute(f"UPDATE {table} SET track_id=? WHERE track_id=?", (heir["id"], tid))
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        marks = ",".join("?" * len(chunk))
        for table, col in (("analysis", "track_id"), ("analysis_failures", "track_id"), ("lyrics", "track_id"),
                           ("source_links", "track_id"), ("tracks", "id")):
            con.execute(f"DELETE FROM {table} WHERE {col} IN ({marks})", chunk)
    con.execute("DELETE FROM source_links WHERE destination=?", (source,))
    con.commit()
    _drop_art_files(local=source == "local")
    return len(ids)


def _drop_art_files(local: bool = False):
    """Cached cover images go with the data they belong to (they are re-fetched when needed)."""
    from undertone import art
    import shutil
    art.clear_cache()
    if local:
        shutil.rmtree(art.local_dir(), ignore_errors=True)


def delete_spotify_data(con):
    """Remove everything that came from Spotify, and what is keyed to it: the tables, analysis batch
    files, the skill's last_playlist.txt, and the WAL so no deleted pages linger on disk."""
    for table in ("analysis", "analysis_failures", "lyrics", "tracks", "playlists", "source_links"):
        con.execute(f"DELETE FROM {table}")
    con.execute("DELETE FROM jobs")
    con.commit()
    con.execute("VACUUM")
    con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    bdir = config.batch_dir()
    if bdir.is_dir():
        for f in list(bdir.glob("*.json")):
            f.unlink(missing_ok=True)
    (config.data_dir() / "last_playlist.txt").unlink(missing_ok=True)
    _drop_art_files(local=True)
