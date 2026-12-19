"""Track identity across platforms: duplicate grouping and cross-platform matching.

Strict identity rule (two tracks are "the same song" only if):
- they share an ISRC (merge), or
- they don't have *differing* ISRCs, and they have the same non-empty normalised main artist,
  the same normalised title (only "feat.", "official video" and similar noise removed; version words
  kept), both durations known and within 2 seconds, and the same set of version words
  (remix, live, acoustic, sped up, ...).
Anything less (missing artist or duration, a remix vs the original, two different "Intro"s) stays separate.
"""
from __future__ import annotations

import re

from undertone.lyrics import _cov, norm

DURATION_TOLERANCE_MS = 2000
VERSION_WORDS = ["remix", "mix", "live", "acoustic", "sped up", "slowed", "reverb", "edit", "instrumental", "karaoke",
                 "demo", "cover", "remaster", "version", "unplugged", "extended", "nightcore", "8d"]
_VERSION_RX = [(w, re.compile(r"(?<![a-z0-9])" + w.replace(" ", r"[\s-]*") + r"(?:ed|s)?(?![a-z0-9])", re.I))
               for w in VERSION_WORDS]
_ARTIST_NOISE = re.compile(r"\s*(-\s*topic|vevo|official)$", re.I)
_FEAT = re.compile(r"\s*[\(\[]\s*(?:feat\.?|ft\.?|featuring|with)\s[^\)\]]*[\)\]]|\s+(?:feat\.?|ft\.?|featuring)\s.+$", re.I)
_NOISE = re.compile(r"\s*[\(\[]?\s*(?:official\s+(?:music\s+)?(?:video|audio|lyric\s+video|visuali[sz]er)|lyric\s+video|"
                    r"lyrics?|audio|hd|hq|4k|m/?v|video\s+oficial|clip\s+officiel)\s*[\)\]]?\s*$", re.I)


def clean_artist(name: str) -> str:
    name = _ARTIST_NOISE.sub("", (name or "").strip())
    return re.sub(r"^the\s+", "", name, flags=re.I)


def strip_noise(title: str) -> str:
    """Remove feat. credits and 'official video'-style noise; keep version words."""
    t = title or ""
    for _ in range(3):
        t2 = _NOISE.sub("", _FEAT.sub("", t)).strip(" -–—")
        if t2 == t:
            break
        t = t2
    return t or (title or "").strip()


# Backwards-compatible name used by adapters for display/search queries.
full_clean_title = strip_noise


def versions(title: str) -> frozenset:
    t = (title or "").lower()
    return frozenset(w for w, rx in _VERSION_RX if rx.search(t))


def split_video_title(title: str, channel: str = "") -> tuple[str, str]:
    """YouTube titles are often 'Artist - Title (Official Video)'; 'Artist - Topic' channels are clean."""
    if channel and channel.lower().endswith(" - topic"):
        return channel[:-8].strip(), title
    m = re.match(r"^\s*(.+?)\s+[-–—]\s+(.+)$", title or "")
    if m:
        return m.group(1).strip(), m.group(2).strip()
    return (channel or "").strip(), (title or "").strip()


def main_artist(artists) -> str:
    main = artists[0] if isinstance(artists, (list, tuple)) and artists else (artists or "")
    return norm(clean_artist(str(main)))


def title_key(title: str, artists) -> str | None:
    """Candidate key for the title rule: 'artist|title|versions', or None when the artist is unknown."""
    a = main_artist(artists)
    t = norm(strip_noise(title))
    if not a or not t:
        return None
    return f"{a}|{t}|{','.join(sorted(versions(title)))}"


def group_key(title: str, artists) -> str:
    """Kept for callers that only need the candidate key (no duration/ISRC check)."""
    return title_key(title, artists) or ""


def same_song(a: dict, b: dict) -> bool:
    """a/b: {title, artists, duration_ms, isrc}."""
    ia, ib = (a.get("isrc") or "").upper(), (b.get("isrc") or "").upper()
    if ia and ib:
        return ia == ib
    ka, kb = title_key(a.get("title") or "", a.get("artists")), title_key(b.get("title") or "", b.get("artists"))
    if not ka or ka != kb:
        return False
    da, db_ = a.get("duration_ms"), b.get("duration_ms")
    return bool(da and db_ and abs(da - db_) <= DURATION_TOLERANCE_MS)


def score(track: dict, cand: dict) -> float:
    """track/cand: {title, artists(list), duration_ms, isrc}. ~0..4.5; >= 2.4 is a confident match.
    A different version (remix vs original, live, sped up...) never matches."""
    ti, ci = (track.get("isrc") or "").upper(), (cand.get("isrc") or "").upper()
    if ti and ci:
        return 5.0 if ti == ci else 0.0
    if versions(track.get("title") or "") != versions(cand.get("title") or ""):
        return 0.0
    t_title = strip_noise(track.get("title") or "")
    c_title = strip_noise(cand.get("title") or "")
    t_art = " ".join(track.get("artists") or [])
    c_art = " ".join(cand.get("artists") or [])
    s = 2 * max(_cov(t_title, c_title), _cov(c_title, t_title) * 0.9)
    s += max(_cov(clean_artist((track.get("artists") or [""])[0]), c_art),
             _cov(clean_artist((cand.get("artists") or [""])[0]), t_art))
    td, cd = track.get("duration_ms") or 0, cand.get("duration_ms") or 0
    if td and cd:
        diff = abs(td - cd) / 1000
        if diff > 20:
            return 0.0
        s += 1.0 if diff <= 3 else 0.5 if diff <= 8 else 0.0
    return s


def best(track: dict, candidates: list[dict], threshold: float = 2.4):
    top, top_s = None, 0.0
    for c in candidates or []:
        sc = score(track, c)
        if sc > top_s:
            top, top_s = c, sc
    return top if top_s >= threshold else None
