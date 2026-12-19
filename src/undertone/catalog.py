"""Query the analysed library: filters, facets, song detail."""
from __future__ import annotations

from undertone.analysis import MOODS
from undertone.storage import jl

SORTS = ("added", "title", "artist", "energy", "match")


def _https(url):
    """Only https links ever reach the UI (no javascript:, data: or plain-http song links)."""
    return url if isinstance(url, str) and url.startswith("https://") else None


def _row_to_item(r, include_lyrics_status=True) -> dict:
    moods = jl(r["moods"], None)
    item = {
        "id": r["id"], "title": r["name"], "artists": jl(r["artists"], []), "album": r["album"],
        "duration_ms": r["duration_ms"], "added_at": r["added_at"], "uri": r["uri"],
        "analysed": moods is not None,
        "languages": jl(r["languages"], []) if moods is not None else [],
        "moods": moods or {},
        "themes": jl(r["themes"], []) if moods is not None else [],
        "summary": r["summary"] if moods is not None else None,
        "energy": r["energy"] if moods is not None else None,
        "basis": r["basis"] if moods is not None else None,
        "confidence": r["confidence"] if moods is not None else None,
        "edited": bool(r["edited"]) if moods is not None and r["edited"] is not None else False,
    }
    if include_lyrics_status:
        item["lyrics_status"] = r["lstatus"] or "not_fetched"
    return item


BASE_SQL = """SELECT t.id, t.name, t.artists, t.album, t.duration_ms, t.added_at, t.uri,
       COALESCE(t.source,'spotify') AS source, t.source_id, t.group_id, t.url, t.path, t.art_url, t.art_small,
       an.languages, an.moods, an.themes, an.summary, an.energy, an.basis, an.confidence, an.edited,
       l.status AS lstatus
  FROM tracks t
  LEFT JOIN analysis an ON an.track_id=t.id
  LEFT JOIN lyrics l ON l.track_id=t.id
 WHERE t.liked=1"""


def _rank(item):
    from undertone.storage import SOURCE_PRIORITY
    src = item["sources"][0]["source"] if item.get("sources") else "spotify"
    return (not item["analysed"], item["lyrics_status"] not in ("found", "instrumental"),
            SOURCE_PRIORITY.index(src) if src in SOURCE_PRIORITY else 99)


def all_items(con, analysed_only=False, merge=True) -> list[dict]:
    """Library items; with ``merge`` the same song from several platforms (or a local file) is one item
    with ``sources`` listing every copy, represented by its analysed/best member. ``art`` is a short
    version tag when a cover exists (the UI loads ``/api/art/<id>?v=<art>``), else None."""
    from undertone import art
    rows = con.execute(BASE_SQL + " ORDER BY t.added_at DESC").fetchall()
    covers = art.enabled()
    art_rows: dict[str, list] = {}
    groups: dict[str, list] = {}
    order = []
    for r in rows:
        if covers and r["art_url"]:
            art_rows.setdefault((r["group_id"] or r["id"]) if merge else r["id"], []).append(r)
        it = _row_to_item(r)
        it["sources"] = [{"source": r["source"], "id": r["id"], "url": _https(r["url"])}]
        key = (r["group_id"] or r["id"]) if merge else r["id"]
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(it)
    out = []
    for key in order:
        members = sorted(groups[key], key=_rank)
        best = dict(members[0])
        best["sources"] = [s for m in members for s in m["sources"]]
        best["added_at"] = max((m["added_at"] or "") for m in members) or None
        best["art"] = art.version(art.choose(art_rows.get(key, []), best["id"])[0])
        if analysed_only and not best["analysed"]:
            continue
        out.append(best)
    return out


def parse_mood_filters(specs) -> dict:
    """['sadness>=2', 'love:1'] -> {'sadness': 2, 'love': 1}"""
    need = {}
    for cond in specs or []:
        cond = cond.replace(":", ">=")
        m, _, lvl = cond.partition(">=")
        m = m.strip()
        if m not in MOODS:
            raise ValueError(f"unknown mood '{m}'. Valid: {', '.join(MOODS)}")
        try:
            need[m] = max(0, min(3, int(lvl or 1)))
        except ValueError:
            raise ValueError(f"bad mood level in '{cond}'")
    return need


def query(con, *, q: str = "", langs=None, moods: dict | None = None, any_mood=False, theme: str = "",
          energy_min=None, energy_max=None, basis=None, status: str = "", sort: str = "added", sources=None,
          sort_moods=None, offset=0, limit=None) -> tuple[list[dict], int]:
    """Filter the library. ``status``: '' | analysed | unanalysed | no_lyrics | edited."""
    items = all_items(con)
    langs = set(langs or [])
    moods = moods or {}
    ql = (q or "").strip().lower()
    th = (theme or "").strip().lower()
    out = []
    want_sources = set(sources or [])
    for it in items:
        if want_sources and not ({s["source"] for s in it.get("sources") or []} & want_sources):
            continue
        if status == "analysed" and not it["analysed"]:
            continue
        if status == "unanalysed" and it["analysed"]:
            continue
        if status == "no_lyrics" and it["lyrics_status"] in ("found", "instrumental"):
            continue
        if status == "edited" and not it["edited"]:
            continue
        if langs and not (set(it["languages"]) & langs):
            continue
        if moods:
            M = it["moods"]
            if any_mood:
                if not any(M.get(m, 0) >= v for m, v in moods.items()):
                    continue
            elif any(M.get(m, 0) < v for m, v in moods.items()):
                continue
        if energy_min is not None and (it["energy"] or 0) < energy_min:
            continue
        if energy_max is not None and (it["energy"] or 99) > energy_max:
            continue
        if basis and it["basis"] not in set(basis if isinstance(basis, (list, tuple, set)) else [basis]):
            continue
        if th and not any(th in t for t in it["themes"]) and th not in (it["summary"] or "").lower():
            continue
        if ql:
            hay = " ".join([it["title"] or "", " ".join(it["artists"]), it["album"] or "",
                            " ".join(it["themes"]), it["summary"] or ""]).lower()
            if ql not in hay:
                continue
        out.append(it)
    if sort_moods:
        out.sort(key=lambda x: -sum(x["moods"].get(m, 0) for m in sort_moods))
    elif sort == "title":
        out.sort(key=lambda x: (x["title"] or "").lower())
    elif sort == "artist":
        out.sort(key=lambda x: (x["artists"][0].lower() if x["artists"] else ""))
    elif sort == "energy":
        out.sort(key=lambda x: -(x["energy"] or 0))
    elif sort == "match" and moods:
        out.sort(key=lambda x: -sum(x["moods"].get(m, 0) for m in moods))
    total = len(out)
    if limit is not None:
        out = out[offset:offset + limit]
    return out, total


def facets(con) -> dict:
    srcs: dict[str, int] = {}
    for it in all_items(con):
        for sname in {s["source"] for s in it.get("sources") or []}:
            srcs[sname] = srcs.get(sname, 0) + 1
    items = all_items(con, analysed_only=True)
    langs: dict[str, int] = {}
    themes: dict[str, int] = {}
    mood_tot = {m: 0 for m in MOODS}
    for it in items:
        for code in dict.fromkeys(it["languages"]):  # every language of the song, as the filter matches
            langs[code] = langs.get(code, 0) + 1
        for t in it["themes"]:
            themes[t] = themes.get(t, 0) + 1
        for m, v in it["moods"].items():
            if m in mood_tot and v >= 2:
                mood_tot[m] += 1
    return {
        "languages": sorted(langs.items(), key=lambda kv: -kv[1]),
        "themes": sorted(themes.items(), key=lambda kv: -kv[1])[:60],
        "sources": sorted(srcs.items(), key=lambda kv: -kv[1]),
        "moods": mood_tot,
    }


def _synced_lines(lrc) -> list[dict] | None:
    """Time-synced lyrics as ``[{"t": ms, "text": line}]`` (None when the source had only plain lyrics)."""
    from undertone.lyrics import parse_lrc
    lines = parse_lrc(lrc) if lrc else []
    return lines if sum(1 for ln in lines if ln["text"]) >= 3 else None


def detail(con, track_id: str) -> dict | None:
    from undertone import art
    r = con.execute("""SELECT t.*, l.status AS lstatus, l.source AS lsource, l.plain AS lplain, l.synced,
                              l.lrc AS llrc, l.url AS lurl, l.wrong AS lwrong,
                              an.languages, an.moods, an.themes, an.summary, an.energy, an.basis, an.confidence,
                              an.edited, an.provider, an.model, an.analyzed_at
                         FROM tracks t LEFT JOIN lyrics l ON l.track_id=t.id
                         LEFT JOIN analysis an ON an.track_id=t.id WHERE t.id=?""", (track_id,)).fetchone()
    if not r:
        return None
    item = _row_to_item(r)
    members = con.execute("SELECT id, COALESCE(source,'spotify') AS source, url, path FROM tracks "
                          "WHERE (group_id=? AND group_id IS NOT NULL) OR id=?", (r["group_id"], r["id"])).fetchall()
    src = r["source"] or "spotify"
    spotify_member = next((m for m in members if m["source"] == "spotify"), None)
    item.update({
        "lyrics": r["lplain"], "lyrics_source": r["lsource"], "isrc": r["isrc"], "explicit": bool(r["explicit"]),
        "lyrics_lines": _synced_lines(r["llrc"]), "lyrics_url": _https(r["lurl"]),
        "lyrics_wrong": len(jl(r["lwrong"], []) or []),
        "provider": r["provider"], "model": r["model"], "analyzed_at": r["analyzed_at"],
        "source": src, "url": _https(r["url"]),
        "spotify_url": f"https://open.spotify.com/track/{spotify_member['id']}" if spotify_member else None,
        "sources": [{"source": m["source"], "id": m["id"], "url": _https(m["url"])} for m in members],
        "art": art.version(art.for_track(con, r["id"])[0]) if art.enabled() else None,
    })
    return item


def compact_line(it: dict) -> str:
    """The CLI's token-efficient one-line format."""
    mood_s = " ".join(f"{k}{v}" for k, v in sorted(it["moods"].items(), key=lambda kv: -kv[1]) if v)
    return (f"{it['id']} | {it['title']} — {', '.join(it['artists'])} | {'/'.join(it['languages'])} | "
            f"E{it['energy'] or '?'} | {mood_s} | {'; '.join(it['themes'])} | {it['summary']} | basis={it['basis']}")
