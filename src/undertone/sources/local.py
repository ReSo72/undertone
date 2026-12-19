"""A local music folder: works fully offline, no account.

- Library: scans audio files; tags (title/artist/album/ISRC/duration and embedded lyrics) come from
  the optional ``mutagen`` package (``pip install undertone[local]``); without it the
  "Artist - Title.ext" file name is used.
- Export: playlists as M3U8 (local files) and CSV (any source; never lyrics).
- Song list files (a transfer tool's CSV/TSV, or "Artist - Title" lines) can be imported here too, e.g. songs
  from a music service Undertone can't read. They get ids "f-..." and a folder scan never removes them.
"""
from __future__ import annotations

import csv
import hashlib
import io
import os
import re
from pathlib import Path

from undertone.sources.base import MusicSource, SourceError, SourceSpec

AUDIO = {".mp3", ".flac", ".m4a", ".mp4", ".aac", ".ogg", ".oga", ".opus", ".wav", ".wma", ".aiff", ".aif", ".alac"}
MAX_FILES = 200_000

SPEC = SourceSpec(
    "local", "Local music folder", "folder", library=True, export=True, file_import=True,
    note="Scans a folder of audio files (tags via the optional mutagen package). Export playlists as M3U8 or CSV. "
         "You can also import a song list file (a CSV from a transfer tool, or 'Artist - Title' lines). "
         "Fully offline.")


def mutagen_available() -> bool:
    try:
        import mutagen  # noqa: F401
        return True
    except ImportError:
        return False


def _first(tags, *keys):
    for k in keys:
        try:
            v = tags.get(k)
        except Exception:
            v = None
        if v:
            if isinstance(v, (list, tuple)):
                v = v[0]
            v = str(getattr(v, "text", [v])[0] if hasattr(v, "text") else v).strip()
            if v:
                return v
    return None


def read_tags(path: Path) -> dict:
    """{title, artists, album, isrc, duration_ms, lyrics} from tags, falling back to the file name."""
    info = {"title": None, "artists": [], "album": None, "isrc": None, "duration_ms": None, "lyrics": None}
    if mutagen_available():
        try:
            import mutagen
            easy = mutagen.File(str(path), easy=True)
            if easy is not None:
                if getattr(easy, "info", None) and getattr(easy.info, "length", None):
                    info["duration_ms"] = int(easy.info.length * 1000)
                tags = easy.tags or {}
                info["title"] = _first(tags, "title")
                artist = _first(tags, "artist", "albumartist")
                info["artists"] = [a.strip() for a in artist.split(";")] if artist else []
                info["album"] = _first(tags, "album")
                info["isrc"] = _first(tags, "isrc")
            raw = mutagen.File(str(path))
            if raw is not None and raw.tags:
                for k in list(raw.tags.keys()):
                    ks = str(k)
                    if ks.startswith("USLT") or ks.lower() in ("lyrics", "unsyncedlyrics", "\xa9lyr"):
                        val = raw.tags[k]
                        text = getattr(val, "text", val)
                        if isinstance(text, (list, tuple)):
                            text = text[0] if text else ""
                        if str(text).strip():
                            info["lyrics"] = str(text).strip()
                            break
        except Exception:
            pass
    if not info["title"]:
        stem = path.stem
        if " - " in stem:
            a, t = stem.split(" - ", 1)
            info["title"], info["artists"] = t.strip(), info["artists"] or [a.strip()]
        else:
            info["title"] = stem
    return info


class LocalSource(MusicSource):
    spec = SPEC

    def folder(self) -> Path | None:
        f = (self.settings.get("folder") or "").strip()
        return Path(f) if f else None

    def configured(self) -> bool:
        f = self.folder()
        return bool(f and f.is_dir())

    def connected(self) -> bool:
        return self.configured()

    def status(self) -> dict:
        return {"connected": self.connected(), "folder": str(self.folder()) if self.folder() else None,
                "tags": mutagen_available(), "imported": int(self.settings.get("imported") or 0)}

    def disconnect(self):
        from undertone.sources.base import save_settings_for
        save_settings_for("local", {"folder": ""})
        self.settings["folder"] = ""

    def sync(self, con, full=True, progress=None, cancel=None):
        from undertone import storage
        root = self.folder()
        if not root or not root.is_dir():
            raise SourceError("choose an existing music folder first", code="not_configured")
        files = []
        for dirpath, dirs, names in os.walk(root, followlinks=False):
            # never descend into symlinks or Windows junctions (they can point anywhere)
            dirs[:] = [d for d in dirs if not _is_link(Path(dirpath) / d)]
            for n in names:
                if "\n" in n or "\r" in n:
                    continue  # would break playlist files
                if _is_link(Path(dirpath) / n):
                    continue
                if Path(n).suffix.lower() in AUDIO:
                    files.append(Path(dirpath) / n)
                    if len(files) > MAX_FILES:
                        raise SourceError("that folder has more than 200,000 audio files; choose a smaller one")
        from undertone import art
        known = {r["id"] for r in con.execute("SELECT id FROM tracks WHERE source='local' AND liked=1")}
        has_art = {r["id"] for r in con.execute("SELECT id FROM tracks WHERE source='local' AND art_url IS NOT NULL")}
        seen, new, lyrics_found = set(), 0, 0
        for i, p in enumerate(sorted(files)):
            if cancel and cancel.is_set():
                break
            rel = str(p.relative_to(root)).replace("\\", "/")
            sid = hashlib.sha1(rel.encode("utf-8", "surrogatepass")).hexdigest()[:16]
            tags = read_tags(p)
            cover = None
            if storage.source_track_id("local", sid) not in has_art:  # embedded art is read once per file
                data = art.extract_embedded(p)
                cover = (art.store_local(data), None) if data else None
            tid = storage.upsert_source_track(con, "local", sid, title=tags["title"] or p.stem,
                                              artists=tags["artists"] or [""], album=tags["album"] or "",
                                              duration_ms=tags["duration_ms"], isrc=tags["isrc"], path=str(p),
                                              art=cover)
            lrc_file = _sidecar_lrc(p)
            if tags["lyrics"] or lrc_file:
                has = con.execute("SELECT status, lrc FROM lyrics WHERE track_id=?", (tid,)).fetchone()
                if not has or has["status"] != "found" or (lrc_file and not has["lrc"]):
                    from undertone import lyrics as _lyr
                    lrc = lrc_file or (tags["lyrics"] if _lyr.is_lrc(tags["lyrics"]) else None)
                    plain = _lyr.lrc_to_plain(lrc) if lrc else tags["lyrics"]
                    storage.save_lyrics(con, tid, "found", "local-lrc" if lrc_file else "local-tag",
                                        (plain or "")[:20000], 0, lrc=lrc[:60000] if lrc else None,
                                        ref="local-lrc" if lrc_file else "local-tag")
                    lyrics_found += 1
            new += tid not in known
            seen.add(tid)
            if i % 50 == 0:
                con.commit()
                if progress:
                    progress(i + 1, len(files))
        # Songs imported from a song list file ("f-..." ids) aren't files in the folder: keep them.
        keep = seen | {r["id"] for r in con.execute("SELECT id FROM tracks WHERE source='local' AND liked=1 "
                                                    "AND source_id LIKE 'f-%'")}
        gone = storage.unlike_missing(con, "local", keep) if not (cancel and cancel.is_set()) else 0
        con.commit()
        if progress:
            progress(len(files), len(files))
        return {"new": new, "unliked": gone, "source_songs": len(seen), "lyrics_from_tags": lyrics_found}

    ART_BATCH = 25

    def fetch_art(self, rows):
        """Embedded art from the files themselves (no network)."""
        return _fetch_local_art(rows)


def _fetch_local_art(rows) -> dict:
    from undertone import art
    out = {}
    for r in rows:
        p = Path(r["path"]) if r["path"] else None
        if p and p.is_file() and not _is_link(p):
            data = art.extract_embedded(p)
            ref = art.store_local(data) if data else None
            if ref:
                out[r["id"]] = (ref, None)
    return out


def _sidecar_lrc(p: Path) -> str | None:
    """Synced lyrics in a "<same name>.lrc" file next to the audio file (what most players write)."""
    side = p.with_suffix(".lrc")
    try:
        if side.is_file() and not _is_link(side) and side.stat().st_size <= 256 * 1024:
            raw = side.read_bytes()
            for enc in ("utf-8-sig", "cp1256", "latin-1"):
                try:
                    text = raw.decode(enc)
                    break
                except UnicodeDecodeError:
                    continue
            from undertone.lyrics import is_lrc
            return text if is_lrc(text) else None
    except OSError:
        return None
    return None


LOSSY_OTHER = {".mid", ".midi", ".ape", ".dsf", ".dff", ".mka", ".webm", ".m4b", ".caf", ".amr", ".ra", ".au"}


def survey(root: Path, max_files: int = 50_000, max_seconds: float = 4.0) -> dict:
    """A quick look at a folder before it's scanned: readable? how many supported audio files (by type),
    how many audio-like files Undertone can't read, sidecar .lrc lyrics. Stops early on huge folders."""
    import time as _time
    out = {"readable": os.access(root, os.R_OK | os.X_OK), "supported": 0, "by_type": {}, "unsupported": 0,
           "unsupported_types": [], "lrc": 0, "folders_denied": 0, "truncated": False,
           "tags": mutagen_available()}
    if not out["readable"]:
        return out
    t0, seen, other = _time.monotonic(), 0, set()

    def denied(_err):
        out["folders_denied"] += 1

    for dirpath, dirs, names in os.walk(root, followlinks=False, onerror=denied):
        dirs[:] = [d for d in dirs if not _is_link(Path(dirpath) / d)]
        for n in names:
            seen += 1
            ext = Path(n).suffix.lower()
            if ext in AUDIO:
                out["supported"] += 1
                out["by_type"][ext] = out["by_type"].get(ext, 0) + 1
            elif ext == ".lrc":
                out["lrc"] += 1
            elif ext in LOSSY_OTHER:
                out["unsupported"] += 1
                other.add(ext)
        if seen >= max_files or _time.monotonic() - t0 > max_seconds:
            out["truncated"] = True
            break
    out["unsupported_types"] = sorted(other)
    out["by_type"] = dict(sorted(out["by_type"].items(), key=lambda kv: -kv[1]))
    return out


def _is_link(p: Path) -> bool:
    try:
        return p.is_symlink() or (hasattr(os.path, "isjunction") and os.path.isjunction(p))
    except OSError:
        return True


_CTRL = __import__("re").compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")


def _line(text: str) -> str:
    """One safe playlist line: no CR/LF or other control characters."""
    return _CTRL.sub(" ", str(text or "")).strip()


# ---------------------------------------------------------------- exports
def export_m3u8(name: str, entries: list[dict], root: str | None = None) -> tuple[str, list[dict]]:
    """entries: [{title, artists, duration_ms, path}] -> (playlist text, entries without a usable local file).
    Paths are written relative to the music folder, so the file never reveals where it lives on disk."""
    out = ["#EXTM3U", f"#PLAYLIST:{_line(name)}"]
    missing = []
    base = Path(root).resolve() if root else None
    for e in entries:
        p = e.get("path")
        rel = None
        if p and base and not any(c in p for c in "\r\n"):
            try:
                rel = Path(p).resolve().relative_to(base).as_posix()
            except (ValueError, OSError):
                rel = None
        if not rel:
            missing.append(e)
            continue
        secs = int((e.get("duration_ms") or 0) / 1000) or -1
        label = f"{', '.join(a for a in e.get('artists') or [] if a)} - {e.get('title') or ''}".strip(" -")
        out.append(f"#EXTINF:{secs},{_line(label)}")
        out.append(rel)
    return "\n".join(out) + "\n", missing


def export_csv(entries: list[dict]) -> str:
    """Track list as CSV. Lyrics are never exported."""
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["position", "title", "artists", "album", "duration_seconds", "isrc", "languages", "top_moods",
                "sources"])
    for i, e in enumerate(entries, 1):
        moods = ", ".join(f"{m} {v}" for m, v in sorted((e.get("moods") or {}).items(), key=lambda kv: -kv[1])
                          if v >= 2)
        srcs = " ".join(s.get("url") or f"{s['source']}:{s['source_id']}" for s in e.get("sources") or [])
        row = [i, e.get("title") or "", "; ".join(e.get("artists") or []), e.get("album") or "",
               int((e.get("duration_ms") or 0) / 1000) or "", e.get("isrc") or "", " ".join(e.get("languages") or []),
               moods, srcs]
        w.writerow([_csv_safe(c) for c in row])
    return buf.getvalue()


_FORMULA_START = ("=", "+", "-", "@", "|", "\uff1d", "\uff0b", "\uff0d", "\uff20")  # incl. fullwidth forms
_NUMBER = re.compile(r"[+-]?\d+(\.\d+)?")


def _csv_safe(v):
    """Neutralise spreadsheet formula injection: a cell that starts (after any leading whitespace or line
    breaks) with =, +, -, @, | or their fullwidth forms gets a leading apostrophe. Plain numbers stay as-is."""
    s = str(v)
    if _NUMBER.fullmatch(s):
        return v
    lead = s.lstrip(" \t\r\n")
    if s[:1] in ("\t", "\r", "\n") or lead[:1] in _FORMULA_START:
        return "'" + s
    return v
