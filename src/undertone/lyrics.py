"""Lyrics lookup, strict matching, first good hit wins:

1. LRCLIB (open database, plain + time-synced LRC);
2. NetEase Cloud Music (opt-in; unofficial public endpoints, read-only; synced LRC, strong for Asian songs);
3. YouTube Music (opt-in; unofficial ytmusicapi package; lyrics licensed from LyricFind, plain or synced);
4. lyrics.ovh (plain).

A match needs the same main artist, a matching title and, when both durations are known, a duration
within a few seconds; a different version (remix, live...) never matches. The record a song's lyrics
came from is stored (``ref``), so "wrong lyrics" can skip it and try the next record or source.

Lyrics are cached locally for the user's own analysis and reading. Undertone never
publishes or bulk-exports them.
"""
from __future__ import annotations

import concurrent.futures as cf
import json
import re
import threading
import unicodedata
import urllib.parse

from undertone import storage
from undertone.net import http_json

_FEAT = re.compile(r"\s*[\(\[]\s*(feat\.?|ft\.?|featuring|with)\b.*?[\)\]]", re.I)
_DASH_SUFFIX = re.compile(r"\s+-\s+.*(remaster|version|edit|mix|live|mono|stereo|acoustic|deluxe|from|radio|single|bonus).*$", re.I)
_PARENS = re.compile(r"\s*[\(\[][^\)\]]*[\)\]]")


def clean_title(t: str) -> str:
    t = _FEAT.sub("", t)
    t = _DASH_SUFFIX.sub("", t)
    t2 = _PARENS.sub("", t).strip()
    return t2 or t.strip()


_AR_MAP = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ة": "ه", "ى": "ي", "ؤ": "و", "ئ": "ي", "ـ": ""})


def norm(s: str) -> str:
    s = (s or "").translate(_AR_MAP)
    s = unicodedata.normalize("NFKD", s).lower()
    s = "".join(c for c in s if not unicodedata.combining(c))  # strips accents + Arabic harakat
    return re.sub(r"[^\w]+", " ", s).strip()


def _cov(query: str, target: str) -> float:
    """Fraction of query tokens present in target (handles messy 'Artist - Title (Official)' names)."""
    q, t = set(norm(query).split()), set(norm(target).split())
    if not q:
        return 0.0
    return len(q & t) / len(q)


def _lrclib_score(r, title, artist, dur_s):
    if not (r.get("plainLyrics") or r.get("instrumental")):
        return -9
    blob = f"{r.get('trackName', '')} {r.get('artistName', '')}"
    score = 2 * max(_cov(title, r.get("trackName", "")), _cov(title, blob) * 0.9) + _cov(artist, blob)
    if dur_s and r.get("duration"):
        diff = abs(r["duration"] - dur_s)
        if diff > 15:
            return -9  # different recording/version: reject
        score += 1.0 if diff <= 3 else 0.5 if diff <= 8 else 0
    if r.get("syncedLyrics"):
        score += 0.1
    return score


def _lrclib_pick(results, title, artist, dur_s, threshold=2.4, exclude=()):
    best, best_score = None, -1.0
    for r in results or []:
        if f"lrclib:{r.get('id')}" in exclude:
            continue  # marked wrong for this song
        s = _lrclib_score(r, title, artist, dur_s)
        if s > best_score:
            best, best_score = r, s
    return best if best_score >= threshold else None


def lyrics_lrclib(title, artist, album, dur_s, exclude=()):
    base = "https://lrclib.net/api"
    ct = clean_title(title)
    get = lambda path: http_json(f"{base}/{path}", timeout=20)
    # 1) exact signature (LRCLIB may return a different version -> verify like a search hit)
    if dur_s:
        q = urllib.parse.urlencode({"track_name": ct, "artist_name": artist,
                                    "album_name": album or "", "duration": int(round(dur_s))})
        st, r, _ = get(f"get?{q}")
        if st == 200 and isinstance(r, dict) and _lrclib_pick([r], ct, artist, dur_s, exclude=exclude):
            return r
    # 2) fuzzy searches. q= is what rescues Arabic-script / transliteration mismatches.
    for params in ({"track_name": ct, "artist_name": artist}, {"q": f"{artist} {ct}"},
                   {"q": ct}, {"track_name": ct}):
        st, res, _ = get(f"search?{urllib.parse.urlencode(params)}")
        if st == 200 and isinstance(res, list):
            pick = _lrclib_pick(res, ct, artist, dur_s, exclude=exclude)
            if pick:
                return pick
    # 3) last resort: artist-only search, accept only a near-exact duration + artist match
    if dur_s and artist:
        st, res, _ = get(f"search?{urllib.parse.urlencode({'q': artist})}")
        if st == 200 and isinstance(res, list):
            for r in res:
                if f"lrclib:{r.get('id')}" in exclude:
                    continue
                if (r.get("plainLyrics") and r.get("duration") and abs(r["duration"] - dur_s) <= 1.5
                        and _cov(artist, r.get("artistName", "")) >= 0.99
                        and _cov(ct, r.get("trackName", "")) >= 0.5):
                    return r
    return None


LRCLIB_URL = "https://lrclib.net"

# ----------------------------------------------------------------- LRC helpers
_LRC_TS = re.compile(r"\[(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?\]")
_LRC_META = re.compile(r"^\s*\[(ar|ti|al|by|au|la|re|ve|length|offset|#)\s*:([^\]]*)\]\s*$", re.I)
_LRC_WORD = re.compile(r"<\d{1,3}:\d{1,2}(?:[.:]\d{1,3})?>")  # word-level (enhanced LRC) stamps
MAX_LRC_LINES = 3000


def fmt_ts(ms) -> str:
    ms = max(0, int(ms or 0))
    return f"[{ms // 60000:02d}:{ms // 1000 % 60:02d}.{ms % 1000 // 10:02d}]"


def parse_lrc(text: str | None) -> list[dict]:
    """LRC text -> ``[{"t": milliseconds, "text": line}]`` sorted by time. Handles several stamps on one
    line, an ``[offset:]`` tag and word-level stamps; metadata tags and untimed lines are dropped."""
    if not text:
        return []
    offset = 0
    out = []
    for raw in str(text).splitlines()[:MAX_LRC_LINES]:
        meta = _LRC_META.match(raw)
        if meta:
            if meta.group(1).lower() == "offset":
                try:
                    offset = int(meta.group(2).strip())
                except ValueError:
                    pass
            continue
        stamps, pos = [], 0
        while True:
            m = _LRC_TS.match(raw, pos)
            if not m:
                break
            mi, se, frac = m.group(1), m.group(2), m.group(3) or "0"
            ms = (int(mi) * 60 + int(se)) * 1000 + int(frac.ljust(3, "0")[:3])
            stamps.append(ms)
            pos = m.end()
        if not stamps:
            continue
        line = _LRC_WORD.sub("", raw[pos:]).strip()
        for ms in stamps:
            out.append({"t": max(0, ms - offset), "text": line})
    out.sort(key=lambda x: x["t"])
    return out


def is_lrc(text: str | None) -> bool:
    return sum(1 for ln in parse_lrc(text) if ln["text"]) >= 3


def lrc_to_plain(text: str | None) -> str:
    """Plain lyrics from LRC: the timed lines in order; instrumental gaps (empty lines) become stanza breaks."""
    lines, prev_blank = [], True
    for ln in parse_lrc(text):
        if ln["text"]:
            lines.append(ln["text"])
            prev_blank = False
        elif not prev_blank:
            lines.append("")
            prev_blank = True
    return "\n".join(lines).strip()


def lrc_file(title, artists, album, duration_ms, lrc, plain) -> str:
    """A standalone .lrc file: ID tags, then the synced lines (or the plain lyrics, untimed)."""
    clean = lambda v: re.sub(r"[\r\n\]]+", " ", str(v or "")).strip()
    head = [f"[ti:{clean(title)}]", f"[ar:{clean(', '.join(artists or []))}]"]
    if album:
        head.append(f"[al:{clean(album)}]")
    if duration_ms:
        head.append(f"[length:{int(duration_ms) // 60000:02d}:{int(duration_ms) // 1000 % 60:02d}]")
    head.append("[by:Undertone]")
    body = [f"{fmt_ts(ln['t'])}{ln['text']}" for ln in parse_lrc(lrc)] if lrc else (plain or "").splitlines()
    return "\n".join(head + body) + "\n"


# Credit lines some sources put at the top of LRC files ("作词 : ...", "Composed by: ...").
_CREDIT = re.compile(r"^\s*(作词|作曲|编曲|制作人|监制|混音|母带|和声|录音|吉他|贝斯|鼓|弦乐|出品|发行|词|曲|"
                     r"lyrics?\s+by|composed\s+by|written\s+by|music\s+by|produced\s+by|producer|arranged\s+by|"
                     r"mixed\s+by|mastered\s+by)\s*[:：]", re.I)


def strip_credit_lines(lrc: str) -> str:
    keep = []
    for raw in (lrc or "").splitlines():
        body = _LRC_TS.sub("", raw).strip()
        if body and _CREDIT.match(body):
            continue
        keep.append(raw)
    return "\n".join(keep)


# ------------------------------------------------------------------ NetEase
NETEASE_API = "https://music.163.com/api"
_NETEASE_INSTRUMENTAL = ("纯音乐，请欣赏", "纯音乐, 请欣赏", "此歌曲为没有填词的纯音乐")


def _netease_ok(cand: dict, title: str, artists: list, dur_s: float) -> float:
    """Strict check of one NetEase search hit; returns a score, 0 = not the same recording."""
    from undertone import match
    name = cand.get("name") or ""
    if match.versions(name) != match.versions(title):
        return 0.0
    c_art = " ".join(a.get("name", "") for a in cand.get("artists") or [] if isinstance(a, dict))
    main = artists[0] if artists else ""
    a_cov = max(_cov(main, c_art), _cov(c_art, " ".join(artists)) if c_art else 0.0)
    t_cov = max(_cov(title, name), _cov(name, title))
    c_dur = (cand.get("duration") or 0) / 1000
    if dur_s and c_dur:
        diff = abs(c_dur - dur_s)
        if diff > 3 or a_cov < 0.99 or not (t_cov >= 0.75 or diff <= 1.5):
            return 0.0
        return a_cov + t_cov + (1.0 if diff <= 1.5 else 0.5)
    return a_cov + t_cov if a_cov >= 0.99 and t_cov >= 0.99 else 0.0


def lyrics_netease(title, artists, dur_s, exclude=()):
    """Opt-in: NetEase Cloud Music's public web endpoints (unofficial, read-only, no account).
    Returns ``(plain, lrc, song_id)`` or None."""
    ct = clean_title(title)
    artist = artists[0] if artists else ""
    if not ct or not artist:
        return None
    q = urllib.parse.urlencode({"s": f"{ct} {artist}", "type": 1, "limit": 10, "offset": 0})
    st, res, _ = http_json(f"{NETEASE_API}/search/get?{q}", timeout=15)
    songs = (((res or {}).get("result") or {}).get("songs") or []) if st == 200 and isinstance(res, dict) else []
    ranked = sorted(((_netease_ok(c, ct, artists, dur_s), c) for c in songs if isinstance(c, dict)),
                    key=lambda x: -x[0])
    for score, cand in ranked[:3]:
        if score <= 0:
            break
        sid = cand.get("id")
        if not isinstance(sid, int) or f"netease:{sid}" in exclude:
            continue
        st, lr, _ = http_json(f"{NETEASE_API}/song/lyric?id={sid}&lv=1&tv=-1", timeout=15)
        lrc = (((lr or {}).get("lrc") or {}).get("lyric") or "") if st == 200 and isinstance(lr, dict) else ""
        if not lrc or any(x in lrc for x in _NETEASE_INSTRUMENTAL):
            continue
        lrc = strip_credit_lines(lrc)
        if not is_lrc(lrc):
            continue
        return lrc_to_plain(lrc), lrc[:60000], sid
    return None


def lyrics_ovh(title, artist):
    url = f"https://api.lyrics.ovh/v1/{urllib.parse.quote(artist)}/{urllib.parse.quote(clean_title(title))}"
    for _ in range(2):
        st, r, _ = http_json(url, timeout=15)
        if st != 0:
            break
    if st == 200 and isinstance(r, dict) and (r.get("lyrics") or "").strip():
        return r["lyrics"].strip()
    return None


_yt_local = threading.local()


def _yt():
    """Per-thread YTMusic client (optional dependency: pip install ytmusicapi)."""
    if not hasattr(_yt_local, "c"):
        try:
            from ytmusicapi import YTMusic
            _yt_local.c = YTMusic()
        except Exception:
            _yt_local.c = None
    return _yt_local.c


def lyrics_ytmusic(title, artists, dur_s):
    """YouTube Music lyrics (licensed from LyricFind/Musixmatch). Strong Arabic/Russian coverage."""
    yt = _yt()
    if yt is None:
        return None
    ct = clean_title(title)
    artist = artists[0] if artists else ""
    try:
        results = yt.search(f"{ct} {artist}", filter="songs", limit=5) or []
    except Exception:
        return None
    best, best_score = None, 0.0
    for r in results[:5]:
        r_artists = " ".join(a.get("name", "") for a in (r.get("artists") or []))
        a_cov = max([_cov(a, r_artists) for a in artists] or [0])
        t_cov = _cov(ct, r.get("title", ""))
        diff = abs((r.get("duration_seconds") or 0) - dur_s) if dur_s and r.get("duration_seconds") else 99
        # Must be the same artist, plus either the title matches or the duration is near-identical
        # (the duration check rescues Arabic-script vs transliterated titles).
        if a_cov < 0.5 or not (t_cov >= 0.5 or diff <= 3):
            continue
        if diff > 20:
            continue
        score = a_cov + t_cov + (1 if diff <= 3 else 0.5 if diff <= 8 else 0)
        if score > best_score:
            best, best_score = r, score
    if not best or not best.get("videoId"):
        return None
    try:
        lid = yt.get_watch_playlist(videoId=best["videoId"]).get("lyrics")
        if not lid:
            return None
        lrc = None
        try:  # newer ytmusicapi versions can return time-synced lines
            got = yt.get_lyrics(lid, timestamps=True) or {}
        except TypeError:
            got = yt.get_lyrics(lid) or {}
        lines = got.get("lyrics")
        if got.get("hasTimestamps") and isinstance(lines, list):
            lrc = "\n".join(f"{fmt_ts(getattr(ln, 'start_time', 0) or 0)}{getattr(ln, 'text', '')}" for ln in lines)
            txt = lrc_to_plain(lrc)
        else:
            txt = (lines if isinstance(lines, str) else "").strip()
        return (txt, lrc, best["videoId"]) if txt else None
    except Exception:
        return None


def _wrong_for(exclude, source: str) -> bool:
    return any(x == source or x.startswith(source + ":") for x in exclude)


def fetch_one(row, use_ytmusic: bool = False, use_netease: bool = False, exclude=()):
    """Look one song up. Returns ``(track_id, status, source, plain, synced, lrc, ref, url)``.
    ``exclude``: records or sources marked wrong for this song (``lrclib:123``, ``lyrics.ovh``...)."""
    title, album = row["name"], row["album"]
    artists = json.loads(row["artists"] or "[]")
    artist = artists[0] if artists else ""
    dur_s = (row["duration_ms"] or 0) / 1000
    exclude = set(exclude or ())
    try:
        r = lyrics_lrclib(title, artist, album, dur_s, exclude) if exclude else lyrics_lrclib(title, artist, album, dur_s)
        if r:
            ref = f"lrclib:{r['id']}" if r.get("id") else "lrclib"
            if r.get("instrumental") and not r.get("plainLyrics"):
                return row["id"], "instrumental", "lrclib", None, 0, None, ref, LRCLIB_URL
            lrc = r.get("syncedLyrics") or None
            return row["id"], "found", "lrclib", r["plainLyrics"], int(bool(lrc)), lrc, ref, LRCLIB_URL
        if use_netease:
            hit = lyrics_netease(title, artists, dur_s, exclude)
            if hit:
                plain, lrc, nid = hit
                return (row["id"], "found", "netease", plain, 1, lrc, f"netease:{nid}",
                        f"https://music.163.com/#/song?id={nid}")
        if use_ytmusic and not _wrong_for(exclude, "ytmusic"):
            hit = lyrics_ytmusic(title, artists, dur_s)
            if hit:
                txt, lrc, vid = hit if isinstance(hit, tuple) else (hit, None, None)
                return (row["id"], "found", "ytmusic", txt, int(bool(lrc)), lrc,
                        f"ytmusic:{vid}" if vid else "ytmusic",
                        f"https://music.youtube.com/watch?v={vid}" if vid else "https://music.youtube.com")
        if not _wrong_for(exclude, "lyrics.ovh"):
            txt = lyrics_ovh(title, artist)
            if txt:
                return row["id"], "found", "lyrics.ovh", txt, 0, None, "lyrics.ovh", "https://lyrics.ovh"
        return row["id"], "not_found", None, None, 0, None, None, None
    except Exception as e:  # keep going on any single failure
        return row["id"], "error", str(e)[:200], None, 0, None, None, None


def ytmusic_available() -> bool:
    try:
        import ytmusicapi  # noqa: F401
        return True
    except Exception:
        return False


def pending_rows(con, retry_missing=False, limit=None):
    where = "l.track_id IS NULL OR l.status='error'"
    if retry_missing:
        where += " OR l.status='not_found'"
    # A song liked on several platforms needs lyrics only once (same duplicate group).
    rows = con.execute(f"""SELECT t.* FROM tracks t LEFT JOIN lyrics l ON l.track_id=t.id
                           WHERE t.liked=1 AND ({where})
                             AND NOT EXISTS (SELECT 1 FROM tracks t2 JOIN lyrics l2 ON l2.track_id=t2.id
                                             WHERE t2.group_id=t.group_id AND t2.id!=t.id
                                               AND l2.status IN ('found','instrumental'))
                           ORDER BY t.added_at DESC""").fetchall()
    return rows[:limit] if limit else rows


def store_result(con, tid, status, source, plain, synced, lrc=None, ref=None, url=None):
    storage.save_lyrics(con, tid, status, source, plain, synced, lrc=lrc, ref=ref, url=url)
    if status == "found":  # re-analyse songs that were only guessed before
        con.execute("DELETE FROM analysis WHERE track_id=? AND basis!='lyrics' AND COALESCE(edited,0)=0", (tid,))


def run(con, rows, workers=3, progress=None, cancel=None, use_ytmusic: bool = False,
        use_netease: bool = False) -> dict:
    counts: dict[str, int] = {}
    done = 0
    extra = {"use_netease": True} if use_netease else {}
    with cf.ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        futs = []
        for row in rows:
            wrong = storage.wrong_lyrics(con, row["id"])
            kw = dict(extra, exclude=wrong) if wrong else extra
            futs.append(ex.submit(fetch_one, row, use_ytmusic, **kw))
        try:
            for fut in cf.as_completed(futs):
                res = fut.result()
                status = res[1]
                store_result(con, *res)
                counts[status] = counts.get(status, 0) + 1
                done += 1
                # Commit before reporting progress: the progress callback may write through another
                # connection (job status), which would otherwise wait on our open transaction.
                con.commit()
                if progress:
                    progress(done, len(rows), counts)
                if cancel and cancel.is_set():
                    for f in futs:
                        f.cancel()
                    break
        finally:
            con.commit()
    return counts
