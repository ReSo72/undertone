"""Album and song cover art: capture image URLs at sync, cache images on disk, serve them same-origin.

The browser never loads third-party image hosts (CSP ``img-src 'self'``, privacy, hosted mode behind
Cloudflare Access). ``GET /api/art/<track id>`` serves a cached copy, fetching it on a miss:

- the URL always comes from the database (written at sync), never from the request;
- only ``https`` on an exact host allowlist (plus a few CDN suffixes), checked on every redirect hop;
  no IP literals, credentials or ports; the host must resolve to public addresses only;
- at most ``MAX_BYTES``, a short timeout, and the bytes must be a JPEG, PNG, WebP or GIF;
- the cache is capped (LRU by file time) and failures are remembered for a while (negative cache).

Local files: embedded art is read with mutagen at sync and stored as a small file under
``<data>/art/local``; the database keeps only ``local:<file name>``.
"""
from __future__ import annotations

import hashlib
import ipaddress
import os
import re
import socket
import threading
import time
import urllib.parse
from pathlib import Path

from undertone import config, net

MAX_BYTES = 2 * 1024 * 1024        # remote images
MAX_LOCAL_BYTES = 4 * 1024 * 1024  # embedded art in local files
TIMEOUT = 10
MAX_REDIRECTS = 3
MISS_TTL = 24 * 3600               # retry a permanently failed fetch (403/404, not an image...) after a day
RETRY_TTL = 5 * 60                 # retry a transient failure (network error, 429, 5xx) after 5 minutes
CHECK_TTL = 30 * 24 * 3600         # backfill: retry songs that had no art after 30 days
DEFAULT_CACHE_MB = 300

ALLOWED_HOSTS = frozenset({
    "i.scdn.co", "mosaic.scdn.co", "image-cdn-ak.spotifycdn.com", "image-cdn-fa.spotifycdn.com",  # Spotify
    "i.ytimg.com", "yt3.ggpht.com", "lh3.googleusercontent.com", "yt3.googleusercontent.com",     # YouTube
    "resources.tidal.com",                                                                       # TIDAL
    "lastfm.freetls.fastly.net",                                                                 # Last.fm
})
# Hosts under these domains are allowed too (Apple: is1-ssl.mzstatic.com ...; Google: lh4.ggpht.com ...)
ALLOWED_SUFFIXES = (".mzstatic.com", ".ggpht.com")
_LABEL = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")

LASTFM_PLACEHOLDER = "2a96cbd8b46e442fc41c2b86b821562f"  # Last.fm's grey star "no image"


# ------------------------------------------------------------------ URL policy
def host_allowed(host: str) -> bool:
    host = (host or "").lower()
    if not host or len(host) > 253 or not all(_LABEL.match(p) for p in host.split(".")):
        return False
    try:
        ipaddress.ip_address(host)
        return False  # never an IP literal
    except ValueError:
        pass
    return host in ALLOWED_HOSTS or any(host.endswith(s) and len(host) > len(s) for s in ALLOWED_SUFFIXES)


def check_url(url) -> str | None:
    """The URL if it may be fetched (https, allowlisted host, no credentials/port), else None."""
    if not isinstance(url, str) or not url or len(url) > 2048:
        return None
    if any(c.isspace() or ord(c) < 0x20 or ord(c) == 0x7f for c in url) or "\\" in url:
        return None
    try:
        p = urllib.parse.urlsplit(url)
        port = p.port
    except ValueError:
        return None
    if p.scheme != "https" or p.username is not None or p.password is not None or port is not None:
        return None
    host = p.hostname or ""
    if p.netloc.lower() != host or not host_allowed(host):
        return None
    return urllib.parse.urlunsplit(("https", host, p.path or "/", p.query, ""))


def _resolves_public(host: str) -> bool:
    """Every address the host resolves to must be a public one (defence in depth against odd DNS)."""
    try:
        infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        return False
    try:
        return bool(infos) and all(ipaddress.ip_address(i[4][0].split("%")[0]).is_global for i in infos)
    except ValueError:
        return False


resolves_public = _resolves_public  # tests replace this (no DNS in tests)


# ------------------------------------------------------------ capture helpers
def _pair(big, small=None) -> tuple[str | None, str | None]:
    big, small = check_url(big), check_url(small)
    if not big and small:
        big = small
    return big, (small if small != big else None)


def pick_sized(images) -> tuple[str | None, str | None]:
    """[{url, width, height}] -> (about 300 px, about 64 px). Unknown sizes count as large."""
    imgs = [i for i in images or [] if isinstance(i, dict) and check_url(i.get("url"))]
    if not imgs:
        return None, None
    w = lambda i: int(i.get("width") or i.get("height") or 10_000)
    imgs.sort(key=w)
    big = next((i for i in imgs if w(i) >= 280), imgs[-1])
    small = next((i for i in imgs if w(i) >= 60), imgs[0])
    return _pair(big["url"], small["url"])


def spotify_art(track: dict) -> tuple[str | None, str | None]:
    """A Spotify track object: album.images (640, 300 and 64 px)."""
    return pick_sized(((track or {}).get("album") or {}).get("images"))


def youtube_art(snippet: dict) -> tuple[str | None, str | None]:
    """videos.list snippet.thumbnails. Prefer 'high' (480x360) and 'default' (120x90); shown cropped square."""
    th = (snippet or {}).get("thumbnails") or {}
    url = lambda k: (th.get(k) or {}).get("url")
    big = url("high") or url("standard") or url("medium") or url("maxres") or url("default")
    small = url("default") or url("medium")
    return _pair(big, small)


def tidal_image_url(cover_id: str, size: int) -> str | None:
    """A v1-style album cover UUID -> resources.tidal.com URL (sizes 80, 160, 320, 640, 1280)."""
    if not isinstance(cover_id, str) or not re.fullmatch(r"[0-9a-fA-F-]{32,36}", cover_id):
        return None
    return f"https://resources.tidal.com/images/{cover_id.replace('-', '/')}/{size}x{size}.jpg"


def tidal_art(album: dict | None, artworks: dict | None = None) -> tuple[str | None, str | None]:
    """TIDAL API v2 album resource (JSON:API). Handles ``attributes.imageLinks``, an included
    ``artworks`` resource (``relationships.coverArt``) and a v1 ``cover`` UUID."""
    if not isinstance(album, dict):
        return None, None
    at = album.get("attributes") or {}
    files = []
    for link in at.get("imageLinks") or []:
        if isinstance(link, dict):
            meta = link.get("meta") or {}
            files.append({"url": link.get("href"), "width": meta.get("width"), "height": meta.get("height")})
    rel = (((album.get("relationships") or {}).get("coverArt") or {}).get("data")) or []
    if isinstance(rel, dict):
        rel = [rel]
    for r in rel:
        aw = (artworks or {}).get(r.get("id")) if isinstance(r, dict) else None
        for f in ((aw or {}).get("attributes") or {}).get("files") or []:
            if isinstance(f, dict):
                meta = f.get("meta") or {}
                files.append({"url": f.get("href"), "width": meta.get("width"), "height": meta.get("height")})
    if files:
        return pick_sized(files)
    cover = at.get("cover") or album.get("cover")
    return _pair(tidal_image_url(cover, 320), tidal_image_url(cover, 80))


def apple_art(artwork: dict | None) -> tuple[str | None, str | None]:
    """Apple Music ``attributes.artwork``: a template URL with {w}x{h} (and sometimes {c}, {f})."""
    tpl = (artwork or {}).get("url") if isinstance(artwork, dict) else None
    if not isinstance(tpl, str):
        return None, None
    fill = lambda n: tpl.replace("{w}", str(n)).replace("{h}", str(n)).replace("{c}", "bb").replace("{f}", "jpg")
    return _pair(fill(300), fill(64))


def lastfm_art(images) -> tuple[str | None, str | None]:
    """Last.fm ``image`` list [{#text, size}], ignoring the blank star placeholder."""
    by = {}
    for i in images or []:
        if isinstance(i, dict) and i.get("#text") and LASTFM_PLACEHOLDER not in i["#text"]:
            by[i.get("size")] = i["#text"]
    big = by.get("extralarge") or by.get("large") or by.get("mega") or by.get("medium")
    small = by.get("medium") or by.get("large") or by.get("small")
    return _pair(big, small)


# --------------------------------------------------------------- magic bytes
def sniff(data: bytes) -> str | None:
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    return None


_EXT = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "image/gif": "gif"}


# ------------------------------------------------------------- local files
def local_dir() -> Path:
    return config.data_dir() / "art" / "local"


def extract_embedded(path) -> bytes | None:
    """The front cover (or first picture) embedded in an audio file, via mutagen."""
    try:
        import mutagen
    except ImportError:
        return None
    try:
        f = mutagen.File(str(path))
    except Exception:
        return None
    if f is None:
        return None
    pics: list[tuple[int, bytes]] = []  # (picture type, data); type 3 = front cover
    try:
        for p in getattr(f, "pictures", None) or []:  # FLAC
            pics.append((getattr(p, "type", 0), p.data))
        tags = f.tags
        if tags is not None:
            if hasattr(tags, "getall"):  # ID3 (MP3, AIFF, WAV)
                for p in tags.getall("APIC"):
                    pics.append((getattr(p, "type", 0), p.data))
            covr = tags.get("covr") if hasattr(tags, "get") else None  # MP4
            for c in covr or []:
                pics.append((3, bytes(c)))
            mbp = tags.get("metadata_block_picture") if hasattr(tags, "get") else None  # Ogg Vorbis/Opus
            if mbp:
                import base64

                from mutagen.flac import Picture
                for b in mbp:
                    try:
                        p = Picture(base64.b64decode(b))
                        pics.append((p.type, p.data))
                    except Exception:
                        continue
    except Exception:
        pass
    pics = [(t, d) for t, d in pics if d and len(d) <= MAX_LOCAL_BYTES and sniff(d)]
    if not pics:
        return None
    pics.sort(key=lambda x: x[0] != 3)
    return pics[0][1]


def store_local(data: bytes) -> str | None:
    """Save embedded art under <data>/art/local (deduplicated by content); returns 'local:<name>'."""
    ctype = sniff(data or b"")
    if not ctype or len(data) > MAX_LOCAL_BYTES:
        return None
    name = f"{hashlib.sha256(data).hexdigest()[:32]}.{_EXT[ctype]}"
    d = local_dir()
    d.mkdir(parents=True, exist_ok=True)
    p = d / name
    if not p.exists():
        tmp = p.with_suffix(".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, p)
    return f"local:{name}"


_LOCAL_REF = re.compile(r"^local:([0-9a-f]{32}\.(?:jpg|png|webp|gif))$")


def local_file(ref: str) -> Path | None:
    m = _LOCAL_REF.match(ref or "")
    if not m:
        return None
    p = local_dir() / m.group(1)
    return p if p.is_file() else None


def valid_ref(ref) -> bool:
    return bool(isinstance(ref, str) and (_LOCAL_REF.match(ref) or check_url(ref)))


# ------------------------------------------------------------------ choosing
def version(url: str | None) -> str | None:
    """Short tag for an art URL; the UI puts it in the image URL so a changed cover busts the cache."""
    return hashlib.sha256(url.encode()).hexdigest()[:10] if url else None


def choose(rows, prefer_id: str | None = None) -> tuple[str | None, str | None]:
    """(big, small) for a song: its own art first, then other copies of it by platform priority."""
    from undertone.storage import SOURCE_PRIORITY
    rank = lambda r: (r["id"] != prefer_id,
                      SOURCE_PRIORITY.index(r["source"]) if r["source"] in SOURCE_PRIORITY else 99, r["id"])
    for r in sorted((r for r in rows if r["art_url"] and valid_ref(r["art_url"])), key=rank):
        return r["art_url"], (r["art_small"] if valid_ref(r["art_small"]) else None)
    return None, None


def for_track(con, tid: str) -> tuple[str | None, str | None]:
    row = con.execute("SELECT group_id FROM tracks WHERE id=?", (tid,)).fetchone()
    if not row:
        return None, None
    rows = con.execute("SELECT id, COALESCE(source,'spotify') AS source, art_url, art_small FROM tracks "
                       "WHERE id=? OR (group_id=? AND group_id IS NOT NULL)", (tid, row["group_id"])).fetchall()
    return choose(rows, tid)


def enabled(settings: dict | None = None) -> bool:
    s = (settings or config.load_settings()).get("covers") or {}
    return bool(s.get("enabled", True))


# --------------------------------------------------------------- disk cache
class FetchError(Exception):
    """``permanent``: retrying soon won't help (403/404, not an image, too large, URL not allowed)."""

    def __init__(self, message: str, permanent: bool = True):
        super().__init__(message)
        self.permanent = permanent


class Busy(Exception):
    """Every download slot is taken (or this image is being fetched right now); try again shortly."""


def cache_dir() -> Path:
    return config.data_dir() / "art" / "cache"


def _key(url: str) -> str:
    return hashlib.sha256(url.encode()).hexdigest()[:40]


_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()
_fetch_slots = threading.BoundedSemaphore(4)  # at most 4 image downloads at once
_writes = {"n": 0}


def _lock_for(key: str) -> threading.Lock:
    with _locks_guard:
        if len(_locks) > 512:
            for k in [k for k, v in _locks.items() if not v.locked()]:
                _locks.pop(k, None)
        return _locks.setdefault(key, threading.Lock())


def fetch(url: str) -> tuple[bytes, str]:
    """Download an allowlisted image (redirects followed by hand, each hop re-checked)."""
    current = url
    for _ in range(MAX_REDIRECTS + 1):
        safe = check_url(current)
        if not safe:
            raise FetchError("URL not allowed")
        if not resolves_public(urllib.parse.urlsplit(safe).hostname):
            raise FetchError("host does not resolve to a public address", permanent=False)  # may be a DNS hiccup
        r = net.request("GET", safe, headers={"Accept": "image/webp,image/jpeg,image/png,image/gif;q=0.8"},
                        timeout=TIMEOUT, follow_redirects=False, max_bytes=MAX_BYTES)
        if r.status in (301, 302, 303, 307, 308):
            loc = r.header("location")
            if not loc:
                raise FetchError("redirect without a location")
            current = urllib.parse.urljoin(safe, loc)
            continue
        if r.status == 0:  # no HTTP answer: network error or timeout (or net's size cap)
            too_big = r.body == b"response too large"
            raise FetchError("too large" if too_big else "network error", permanent=too_big)
        if r.status != 200:
            raise FetchError(f"status {r.status}", permanent=r.status in (403, 404, 410))
        if len(r.body) > MAX_BYTES or not r.body:
            raise FetchError("empty or too large")
        ctype = sniff(r.body)
        if not ctype:
            raise FetchError("not an image")
        return r.body, ctype
    raise FetchError("too many redirects")


def _touch(p: Path):
    try:
        if time.time() - p.stat().st_mtime > 3600:
            os.utime(p, None)  # LRU: recently served files stay longest
    except OSError:
        pass


def cache_limit_bytes(settings: dict | None = None) -> int:
    s = (settings or config.load_settings()).get("covers") or {}
    try:
        mb = int(s.get("cache_mb", DEFAULT_CACHE_MB))
    except (TypeError, ValueError):
        mb = DEFAULT_CACHE_MB
    return max(20, min(5000, mb)) * 1024 * 1024


def evict(limit: int | None = None) -> int:
    """Delete the least recently used cached images until the cache is under 80% of its cap."""
    limit = limit if limit is not None else cache_limit_bytes()
    d = cache_dir()
    if not d.is_dir():
        return 0
    files = []
    for p in d.iterdir():
        try:
            st = p.stat()
        except OSError:
            continue
        if p.is_file():
            files.append((st.st_mtime, st.st_size, p))
    total = sum(f[1] for f in files)
    if total <= limit:
        return 0
    removed = 0
    for _, size, p in sorted(files):
        if total <= limit * 0.8:
            break
        try:
            p.unlink()
            total -= size
            removed += 1
        except OSError:
            pass
    return removed


def _miss_ttl(miss: Path) -> int:
    try:
        return RETRY_TTL if miss.read_bytes() == b"t" else MISS_TTL
    except OSError:
        return MISS_TTL


def cached(url: str, wait: bool = True) -> tuple[bytes, str] | None:
    """Image bytes for ``url`` from the cache, downloading on a miss; None if unavailable.

    ``wait=False`` (web requests) never blocks on another download: when all download slots are taken,
    or this image is already being fetched, it raises :class:`Busy` instead of holding a worker thread."""
    if not check_url(url):
        return None
    key = _key(url)
    d = cache_dir()
    p, miss = d / key, d / f"{key}.miss"
    if not wait and p.is_file():  # cache hit: no lock needed (files are replaced atomically)
        try:
            data = p.read_bytes()
        except OSError:
            data = b""
        ctype = sniff(data)
        if ctype:
            _touch(p)
            return data, ctype
    lock = _lock_for(key)
    if not lock.acquire(blocking=wait):
        raise Busy()
    try:
        if p.is_file():
            data = p.read_bytes()
            ctype = sniff(data)
            if ctype:
                _touch(p)
                return data, ctype
            p.unlink(missing_ok=True)
        try:
            if time.time() - miss.stat().st_mtime < _miss_ttl(miss):
                return None  # failed recently: don't hammer the CDN
        except OSError:
            pass
        if not _fetch_slots.acquire(blocking=wait):
            raise Busy()
        try:
            data, ctype = fetch(url)
        except FetchError as e:
            d.mkdir(parents=True, exist_ok=True)
            miss.write_bytes(b"" if e.permanent else b"t")
            return None
        finally:
            _fetch_slots.release()
        d.mkdir(parents=True, exist_ok=True)
        tmp = d / f"{key}.tmp{threading.get_ident()}"
        tmp.write_bytes(data)
        os.replace(tmp, p)
        miss.unlink(missing_ok=True)
    finally:
        lock.release()
    _writes["n"] += 1
    if _writes["n"] % 25 == 1:
        evict()
    return data, ctype


def image_for(con, tid: str, size: int = 300, wait: bool = True) -> tuple[bytes, str, str] | None:
    """(bytes, content type, version) for a track's cover at about ``size`` px, or None.
    ``wait=False``: raise :class:`Busy` rather than wait for a download slot."""
    big, small = for_track(con, tid)
    if not big:
        return None
    ref = small if (size <= 64 and small) else big
    if ref.startswith("local:"):
        p = local_file(ref)
        if not p:
            return None
        data = p.read_bytes()
        ctype = sniff(data)
        return (data, ctype, version(big)) if ctype else None
    if not enabled():
        return None
    got = cached(ref, wait)
    if not got and ref != big:
        got = cached(big, wait)
    return (got[0], got[1], version(big)) if got else None


def clear_cache():
    d = cache_dir()
    if d.is_dir():
        for p in d.iterdir():
            if p.is_file():
                p.unlink(missing_ok=True)


# ------------------------------------------------------------------ backfill
def backfill(con, cancel=None, progress=None, source: str | None = None) -> dict:
    """Fill in covers for songs synced before covers were captured, in batches per platform.

    A song whose platform returns no art is marked as checked and retried after ``CHECK_TTL``.
    A platform that is not connected, out of quota or failing is skipped (its songs stay pending)."""
    from undertone import sources, storage
    rows = storage.art_pending(con, source, retry_after=CHECK_TTL)
    by_src: dict[str, list] = {}
    for r in rows:
        by_src.setdefault(r["source"], []).append(r)
    total, done, found = len(rows), 0, 0
    report: dict[str, dict] = {}
    if progress:
        progress(0, total)
    for sid, items in by_src.items():
        if cancel and cancel.is_set():
            break
        rep = report.setdefault(sid, {"found": 0, "checked": 0})
        try:
            src = sources.get(sid)
            if sid != "local" and not src.connected():
                rep["skipped"] = "not connected"
                done += len(items)
                continue
        except sources.SourceError as e:
            rep["skipped"] = str(e)
            done += len(items)
            continue
        n = max(1, int(getattr(src, "ART_BATCH", 50)))
        for i in range(0, len(items), n):
            if cancel and cancel.is_set():
                break
            batch = items[i:i + n]
            try:
                got = src.fetch_art(batch)
            except sources.SourceError as e:
                rep["skipped"] = "quota" if e.code == "quota" else str(e)[:200]
                done += len(items) - i
                break
            for r in batch:
                big, small = got.get(r["id"]) or (None, None)
                storage.set_art(con, r["id"], big, small)
                rep["checked"] += 1
                if big:
                    rep["found"] += 1
                    found += 1
            con.commit()
            done += len(batch)
            if progress:
                progress(done, total)
    return {"found": found, "checked": sum(r["checked"] for r in report.values()), "pending": total,
            "sources": report}
