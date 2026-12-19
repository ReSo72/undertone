"""Per-song analysis: prompt, JSON validation/repair, batching, cost estimate, storage.

Privacy default: the AI provider receives lyrics (from public lyric sites) keyed
by an opaque per-batch id. Song titles/artists are only included when the user
turns on ``analysis.send_metadata``.
"""
from __future__ import annotations

import concurrent.futures as cf
import json
import re
import time
from pathlib import Path

from undertone import config, storage
from undertone.storage import jl

MOODS = [
    "sadness", "heartbreak", "longing", "nostalgia", "loneliness",
    "love", "romance", "happiness", "hope", "empowerment",
    "anger", "party", "calm", "spiritual", "patriotic",
]
ANALYSIS_VERSION = 1
MAX_ATTEMPTS = 3  # songs that keep failing are skipped until the user asks to retry them
BASES = ("lyrics", "knowledge", "metadata")

SYSTEM_PROMPT = """You are a multilingual music-lyrics analyst (Arabic in every dialect - Egyptian, Levantine, Gulf, Iraqi, Maghrebi - plus English and any other language).

For EVERY track in the input, return one object with:
- "key": the same key you were given.
- "languages": ISO-639-1 codes of the languages sung, main language first. Arabic in any dialect, including Arabizi written in Latin letters, is "ar". Empty list for instrumentals.
- "moods": score EVERY key of moods_schema 0-3 (0 absent, 1 a hint, 2 clearly present, 3 the dominant feeling). Read what the lyrics MEAN, not how the words sound: an upbeat-sounding line over grief is sad; watch for irony; classical Arabic metaphors of longing and separation; breakup songs that are really empowering.
- "themes": 2-6 short lowercase phrases, specific not generic ("missing mother", "homeland/exile", "toxic relationship", "night drive", "faith in god").
- "summary": one honest English sentence on what the song is about. Never quote more than a few words of the lyrics.
- "energy": 1-5 likely intensity (1 slow ballad, 5 hype/club), inferred from the lyrics' style.
- "basis": "lyrics" if you analysed lyrics; "knowledge" if there were no lyrics but you genuinely know the song from its title/artist; "metadata" if you are only guessing.
- "confidence": 0-1; at most 0.4 for "metadata" guesses.
If lyrics start with "[LYRICS DIGEST", they are a faithful paraphrase of the real lyrics: treat them as lyrics.

Reply with JSON only, exactly: {"tracks": [ ...one object per input track... ]}"""


def analysis_schema() -> dict:
    mood_props = {m: {"type": "integer", "minimum": 0, "maximum": 3} for m in MOODS}
    item = {
        "type": "object",
        "properties": {
            "key": {"type": "string"},
            "languages": {"type": "array", "items": {"type": "string"}},
            "moods": {"type": "object", "properties": mood_props, "required": MOODS, "additionalProperties": False},
            "themes": {"type": "array", "items": {"type": "string"}},
            "summary": {"type": "string"},
            "energy": {"type": "integer", "minimum": 1, "maximum": 5},
            "basis": {"type": "string", "enum": list(BASES)},
            "confidence": {"type": "number"},
        },
        "required": ["key", "languages", "moods", "themes", "summary", "energy", "basis", "confidence"],
        "additionalProperties": False,
    }
    return {"type": "object", "properties": {"tracks": {"type": "array", "items": item}},
            "required": ["tracks"], "additionalProperties": False}


# --------------------------------------------------------------- validation
def _int(v, default=0):
    try:
        return int(round(float(v)))
    except (TypeError, ValueError):
        return default


def validate_analysis(x: dict) -> dict:
    """Normalise one analysis object (same rules as the original CLI). Raises ValueError on a missing id."""
    if not isinstance(x, dict):
        raise ValueError("item is not an object")
    tid = x.get("id")
    if not tid:
        raise ValueError("missing id")
    langs = x.get("languages") or []
    if isinstance(langs, str):
        langs = [langs]
    raw_moods = x.get("moods") or {}
    if not isinstance(raw_moods, dict):
        raw_moods = {}
    moods = {m: max(0, min(3, _int(raw_moods.get(m, 0) or 0))) for m in MOODS}
    themes = x.get("themes") or []
    if isinstance(themes, str):
        themes = [t for t in re.split(r"[;,]", themes)]
    themes = [str(t).strip().lower() for t in themes if str(t).strip()][:8]
    energy = x.get("energy")
    energy = max(1, min(5, _int(energy, 3))) if energy not in (None, "") else None
    basis = x.get("basis") if x.get("basis") in BASES else "metadata"
    try:
        conf = float(x.get("confidence", 0.5))
    except (TypeError, ValueError):
        conf = 0.5
    return dict(track_id=str(tid), languages=json.dumps([str(lang).lower()[:3] for lang in langs if str(lang).strip()]),
                moods=json.dumps(moods), themes=json.dumps(themes, ensure_ascii=False),
                summary=str(x.get("summary") or "")[:400], energy=energy, basis=basis,
                confidence=max(0.0, min(1.0, conf)))


_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.I | re.M)
_TRAILING_COMMA = re.compile(r",\s*([}\]])")


def repair_json(text: str):
    """Parse model output that should be JSON: strips code fences/prose, fixes trailing commas."""
    if text is None:
        raise ValueError("empty reply")
    t = _FENCE.sub("", text.strip()).strip()
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        pass
    starts = [i for i in (t.find("{"), t.find("[")) if i >= 0]
    if not starts:
        raise ValueError("no JSON found in reply")
    start = min(starts)
    end = max(t.rfind("}"), t.rfind("]"))
    if end <= start:
        raise ValueError("unterminated JSON in reply")
    core = t[start:end + 1]
    for candidate in (core, _TRAILING_COMMA.sub(r"\1", core),
                      _TRAILING_COMMA.sub(r"\1", core.replace("\u201c", '"').replace("\u201d", '"'))):
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            continue
    raise ValueError("reply is not valid JSON")


def extract_items(obj) -> list:
    if isinstance(obj, dict):
        for k in ("tracks", "songs", "results", "items"):
            if isinstance(obj.get(k), list):
                return obj[k]
        if "key" in obj or "id" in obj:
            return [obj]
        return []
    return obj if isinstance(obj, list) else []


# ------------------------------------------------------------------- storage
def store(con, v: dict, provider: str = "", model: str = "", force: bool = False) -> bool:
    """Insert/replace an analysis. User-edited rows are kept unless ``force``."""
    if not force:
        row = con.execute("SELECT edited FROM analysis WHERE track_id=?", (v["track_id"],)).fetchone()
        if row and row["edited"]:
            return False
    con.execute("""INSERT OR REPLACE INTO analysis(track_id,languages,moods,themes,summary,energy,basis,confidence,
                     version,analyzed_at,provider,model,edited,attempts)
                   VALUES(:track_id,:languages,:moods,:themes,:summary,:energy,:basis,:confidence,
                     :version,:analyzed_at,:provider,:model,0,0)""",
                dict(v, version=ANALYSIS_VERSION, analyzed_at=time.time(), provider=provider, model=model))
    con.execute("DELETE FROM analysis_failures WHERE track_id=?", (v["track_id"],))
    return True


def record_failure(con, track_id: str, error: str = ""):
    con.execute("""INSERT INTO analysis_failures(track_id, attempts, last_error, last_at) VALUES(?,1,?,?)
                   ON CONFLICT(track_id) DO UPDATE SET attempts=attempts+1, last_error=excluded.last_error,
                     last_at=excluded.last_at""", (track_id, (error or "")[:300], time.time()))


def reset_failures(con):
    con.execute("DELETE FROM analysis_failures")
    con.commit()


def apply_override(con, track_id: str, patch: dict) -> dict:
    """User edit of moods/themes/energy/languages/summary. Marks the row as edited."""
    row = con.execute("SELECT * FROM analysis WHERE track_id=?", (track_id,)).fetchone()
    base = {"id": track_id, "languages": [], "moods": {}, "themes": [], "summary": "", "energy": None,
            "basis": "metadata", "confidence": 1.0}
    if row:
        base.update(languages=jl(row["languages"], []), moods=jl(row["moods"], {}), themes=jl(row["themes"], []),
                    summary=row["summary"] or "", energy=row["energy"], basis=row["basis"],
                    confidence=row["confidence"])
    if "moods" in patch and isinstance(patch["moods"], dict):
        base["moods"] = dict(base["moods"], **patch["moods"])
    for k in ("languages", "themes", "summary", "energy"):
        if k in patch:
            base[k] = patch[k]
    v = validate_analysis(base)
    store(con, v, provider=(row["provider"] if row else "") or "manual", model=(row["model"] if row else "") or "",
          force=True)
    con.execute("UPDATE analysis SET edited=1 WHERE track_id=?", (track_id,))
    con.commit()
    return v


# ------------------------------------------------------------- pending/batches
def pending_rows(con, require_lyrics_attempted=True, limit=None, track_ids=None, include_failed=False):
    if track_ids:
        marks = ",".join("?" * len(track_ids))
        rows = con.execute(f"""SELECT t.*, l.status AS lstatus, l.plain FROM tracks t
            LEFT JOIN lyrics l ON l.track_id=t.id WHERE t.id IN ({marks})""", list(track_ids)).fetchall()
        return rows
    rows = con.execute("""SELECT t.*, l.status AS lstatus, l.plain FROM tracks t
        LEFT JOIN lyrics l ON l.track_id=t.id
        LEFT JOIN analysis an ON an.track_id=t.id
        LEFT JOIN analysis_failures f ON f.track_id=t.id
        WHERE t.liked=1 AND (an.track_id IS NULL OR an.version < ?) AND (? OR COALESCE(f.attempts,0) < ?)
          AND NOT EXISTS (SELECT 1 FROM tracks t2 JOIN analysis a2 ON a2.track_id=t2.id
                          WHERE t2.group_id=t.group_id AND t2.id!=t.id)
        ORDER BY t.added_at DESC""", (ANALYSIS_VERSION, int(include_failed), MAX_ATTEMPTS)).fetchall()
    if require_lyrics_attempted:
        rows = [r for r in rows if r["lstatus"] is not None]
    return rows[:limit] if limit else rows


def _lyrics_for_prompt(row, max_chars):
    lyr = row["plain"] or ""
    if len(lyr) > max_chars:
        lyr = lyr[:max_chars] + "\n[...truncated]"
    return lyr or None


def partition(rows, send_metadata: bool):
    """Split rows into (to_ai, instrumental, skipped_no_lyrics)."""
    to_ai, instrumental, skipped = [], [], []
    for r in rows:
        if r["lstatus"] == "instrumental":
            instrumental.append(r)
        elif r["lstatus"] == "found" and r["plain"]:
            to_ai.append(r)
        elif send_metadata:
            to_ai.append(r)
        else:
            skipped.append(r)
    return to_ai, instrumental, skipped


def build_user_message(rows, keys, send_metadata: bool, max_chars: int) -> str:
    items = []
    for key, r in zip(keys, rows):
        item = {"key": key, "lyrics_status": r["lstatus"] or "not_fetched", "lyrics": _lyrics_for_prompt(r, max_chars)}
        if send_metadata:
            item["title"] = r["name"]
            item["artists"] = jl(r["artists"], [])
        items.append(item)
    return json.dumps({"moods_schema": MOODS, "tracks": items}, ensure_ascii=False)


def instrumental_analysis(track_id: str) -> dict:
    return validate_analysis({"id": track_id, "languages": [], "moods": {}, "themes": ["instrumental"],
                              "summary": "Instrumental track (no lyrics).", "energy": None,
                              "basis": "metadata", "confidence": 0.3})


# ---------------------------------------------------------------- estimates
_NON_LATIN = re.compile(r"[^\x00-\u024f]")


def estimate_tokens(text: str) -> int:
    """Rough token count: ~4 chars/token for Latin script, ~2.2 for Arabic/Cyrillic/CJK."""
    if not text:
        return 0
    non_latin = len(_NON_LATIN.findall(text))
    return int((len(text) - non_latin) / 4 + non_latin / 2.2) + 1


OUTPUT_TOKENS_PER_TRACK = 190
SYSTEM_TOKENS = estimate_tokens(SYSTEM_PROMPT) + 120


def estimate(con, provider=None, settings: dict | None = None, limit=None) -> dict:
    settings = settings or config.load_settings()
    a = settings["analysis"]
    rows = pending_rows(con, limit=limit)
    to_ai, instrumental, skipped = partition(rows, a["send_metadata"])
    bs = max(1, int(a["batch_size"]))
    batches = (len(to_ai) + bs - 1) // bs
    in_tok = batches * SYSTEM_TOKENS
    for r in to_ai:
        in_tok += 25 + estimate_tokens(_lyrics_for_prompt(r, a["max_chars"]) or "")
        if a["send_metadata"]:
            in_tok += estimate_tokens(f"{r['name']} {r['artists']}")
    out_tok = int(len(to_ai) * OUTPUT_TOKENS_PER_TRACK * 1.15)  # +15% for low-effort reasoning
    price = provider.price() if provider else None
    cost = round(in_tok / 1e6 * price[0] + out_tok / 1e6 * price[1], 4) if price else None
    # Retries, repair passes for skipped songs and longer-than-average replies: show a range.
    cost_high = round(cost * 1.35, 4) if cost is not None else None
    not_fetched = con.execute("""SELECT COUNT(*) FROM tracks t LEFT JOIN lyrics l ON l.track_id=t.id
                                 WHERE t.liked=1 AND l.track_id IS NULL""").fetchone()[0]
    return {"tracks": len(to_ai), "batches": batches, "instrumental": len(instrumental),
            "skipped_no_lyrics": len(skipped), "lyrics_not_fetched": not_fetched,
            "input_tokens": in_tok, "output_tokens": out_tok, "price_per_mtok": price, "cost_usd": cost,
            "cost_usd_high": cost_high, "gave_up": con.execute(
                "SELECT COUNT(*) FROM analysis_failures WHERE attempts>=?", (MAX_ATTEMPTS,)).fetchone()[0],
            "provider": provider.spec.id if provider else None, "model": provider.model if provider else None}


# --------------------------------------------------------------------- run
def analyse_batch(provider, rows, send_metadata: bool, max_chars: int, on_retry=None):
    """Call the provider for one batch. Returns (validated list, usage tuple, missing rows)."""
    keys = [f"t{i + 1}" for i in range(len(rows))]
    by_key = dict(zip(keys, rows))
    user = build_user_message(rows, keys, send_metadata, max_chars)
    max_tokens = min(32000, 1200 + 400 * len(rows))
    comp = provider.complete(SYSTEM_PROMPT, user, schema=analysis_schema(), max_tokens=max_tokens, on_retry=on_retry)
    items = extract_items(repair_json(comp.text))
    out, seen = [], set()
    for x in items:
        if not isinstance(x, dict):
            continue
        key = str(x.get("key") or x.get("id") or "")
        row = by_key.get(key)
        if row is None or key in seen:
            continue
        seen.add(key)
        try:
            out.append(validate_analysis(dict(x, id=row["id"])))
        except ValueError:
            continue
    missing = [by_key[k] for k in keys if k not in seen]
    return out, (comp.input_tokens, comp.output_tokens), missing


def run(con, provider, settings: dict | None = None, progress=None, cancel=None, limit=None,
        track_ids=None, force=False, log=None, retry_failed=False) -> dict:
    settings = settings or config.load_settings()
    if retry_failed:
        reset_failures(con)
    a = settings["analysis"]
    log = log or (lambda msg: None)
    rows = pending_rows(con, limit=limit, track_ids=track_ids)
    to_ai, instrumental, skipped = partition(rows, a["send_metadata"])
    for r in instrumental:
        store(con, instrumental_analysis(r["id"]), "local", "", force=force)
    con.commit()
    bs = max(1, int(a["batch_size"]))
    batches = [to_ai[i:i + bs] for i in range(0, len(to_ai), bs)]
    totals = {"analysed": 0, "failed": 0, "instrumental": len(instrumental), "skipped_no_lyrics": len(skipped),
              "input_tokens": 0, "output_tokens": 0, "errors": []}
    total_tracks = len(to_ai)
    done_tracks = 0
    if progress:
        progress(0, total_tracks, totals)

    def work(batch):
        out, usage, missing = analyse_batch(provider, batch, a["send_metadata"], a["max_chars"],
                                            on_retry=lambda n, d, e: log(f"retry {n} in {d:.0f}s: {e}"))
        if missing and len(batch) > 1:  # one repair pass: retry the dropped songs individually
            for r in missing[:]:
                try:
                    o2, u2, m2 = analyse_batch(provider, [r], a["send_metadata"], a["max_chars"])
                    out += o2
                    usage = (usage[0] + u2[0], usage[1] + u2[1])
                    if not m2:
                        missing.remove(r)
                except Exception:
                    pass
        return out, usage, missing

    with cf.ThreadPoolExecutor(max_workers=max(1, int(a["concurrency"]))) as ex:
        futs = {}
        it = iter(batches)

        def submit_next():
            if cancel and cancel.is_set():
                return
            b = next(it, None)
            if b is not None:
                futs[ex.submit(work, b)] = b

        for _ in range(max(1, int(a["concurrency"]))):
            submit_next()
        while futs:
            done, _ = cf.wait(list(futs), return_when=cf.FIRST_COMPLETED)
            for fut in done:
                batch = futs.pop(fut)
                try:
                    out, usage, missing = fut.result()
                    for v in out:
                        if store(con, v, provider.spec.id, provider.model, force=force):
                            totals["analysed"] += 1
                    totals["input_tokens"] += usage[0]
                    totals["output_tokens"] += usage[1]
                    totals["failed"] += len(missing)
                    for r in missing:
                        record_failure(con, r["id"], "the model skipped this song")
                except Exception as e:  # provider/parse failure for the whole batch
                    totals["failed"] += len(batch)
                    msg = str(e)
                    if getattr(e, "status", None) not in (0, 401, 403, 429) and "API key" not in msg:
                        for r in batch:  # content/parse failures count against the song; outages don't
                            record_failure(con, r["id"], msg)
                    if msg not in totals["errors"]:
                        totals["errors"].append(msg[:300])
                    log(f"batch failed: {msg}")
                    if getattr(e, "status", None) in (401, 403) or "API key" in msg or "choose a model" in msg:
                        if cancel:
                            cancel.set()
                con.commit()
                done_tracks += len(batch)
                if progress:
                    progress(done_tracks, total_tracks, totals)
                submit_next()
    price = provider.price()
    totals["cost_usd"] = (round(totals["input_tokens"] / 1e6 * price[0] + totals["output_tokens"] / 1e6 * price[1], 4)
                          if price else None)
    totals["cancelled"] = bool(cancel and cancel.is_set())
    return totals


# ------------------------------------------------- Claude Code subagent mode
ID_MAP = "_ids.json"


def export_pending(con, out_dir: Path | None = None, batch_size=25, max_chars=3000, limit=None,
                   send_metadata: bool | None = None) -> dict:
    """Batch files for Claude Code subagents. Unless titles are allowed (``analysis.send_metadata``),
    tracks get anonymous ids and no title/artist/album; the id map stays in a private local file and
    songs without lyrics are left out (nothing to analyse without metadata)."""
    if send_metadata is None:
        send_metadata = bool(config.load_settings()["analysis"]["send_metadata"])
    rows = pending_rows(con, limit=limit)
    if not send_metadata:
        to_ai, _, skipped = partition(rows, False)
        rows = to_ai
    out = Path(out_dir) if out_dir else config.batch_dir()
    out.mkdir(parents=True, exist_ok=True)
    for old in list(out.glob("batch_*.json")) + list(out.glob("result_*.json")) + list(out.glob(ID_MAP)):
        old.unlink()
    files, idmap = [], {}
    for i in range(0, len(rows), batch_size):
        b = i // batch_size + 1
        chunk = []
        for j, r in enumerate(rows[i:i + batch_size]):
            item = {"lyrics_status": r["lstatus"] or "not_fetched", "lyrics": _lyrics_for_prompt(r, max_chars)}
            if send_metadata:
                item = {"id": r["id"], "title": r["name"], "artists": jl(r["artists"], []), "album": r["album"], **item}
            else:
                anon = f"b{b:03d}t{j + 1:02d}"
                idmap[anon] = r["id"]
                item = {"id": anon, **item}
            chunk.append(item)
        p = out / f"batch_{b:03d}.json"
        config.save_json(p, {"moods_schema": MOODS, "tracks": chunk}, private=True)
        files.append(str(p))
    if idmap:
        config.save_json(out / ID_MAP, idmap, private=True)
    return {"pending": len(rows), "batches": files, "anonymous": not send_metadata}


def import_results(con, paths) -> dict:
    known = {r["id"] for r in con.execute("SELECT id FROM tracks")}
    files, idmap = [], {}
    for p in paths:
        pp = Path(p)
        files += sorted(pp.glob("result_*.json")) if pp.is_dir() else [pp]
        mp = (pp if pp.is_dir() else pp.parent) / ID_MAP
        idmap.update(config.load_json(mp, {}) or {})
    ok, problems, skipped_edited = 0, [], 0
    for p in files:
        try:
            data = json.loads(Path(p).read_text(encoding="utf-8"))
        except Exception as e:
            problems.append(f"skip {Path(p).name}: invalid JSON ({e})")
            continue
        for x in extract_items(data):
            try:
                if isinstance(x, dict) and str(x.get("id")) in idmap:
                    x = dict(x, id=idmap[str(x["id"])])
                v = validate_analysis(x)
                if v["track_id"] not in known:
                    raise ValueError(f"unknown track id {v['track_id']}")
            except Exception as e:
                problems.append(f"bad item in {Path(p).name}: {e}")
                continue
            if store(con, v, "claude_code", ""):
                ok += 1
            else:
                skipped_edited += 1
    con.commit()
    left = con.execute("""SELECT COUNT(*) FROM tracks t LEFT JOIN analysis an ON an.track_id=t.id
                          WHERE t.liked=1 AND an.track_id IS NULL""").fetchone()[0]
    return {"imported": ok, "problems": problems, "unanalysed": left, "skipped_edited": skipped_edited}


def stored_row_to_dict(r) -> dict:
    return {"languages": jl(r["languages"], []), "moods": jl(r["moods"], {}), "themes": jl(r["themes"], []),
            "summary": r["summary"], "energy": r["energy"], "basis": r["basis"], "confidence": r["confidence"]}


def storage_counts(con):  # convenience re-export
    return storage.counts(con)
