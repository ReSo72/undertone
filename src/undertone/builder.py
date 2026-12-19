"""Turn a plain-language request into an ordered playlist.

Two stages:
1. ``parse_request`` + ``candidates``: instant, local, deterministic. Powers the
   live preview while the user types (English and Arabic vocabulary).
2. ``refine``: optional AI pass that judges the candidates against the request,
   picks and orders them, and names the playlist.
"""
from __future__ import annotations

import json
import math
import re

from undertone import catalog
from undertone.analysis import MOODS, repair_json
from undertone.lyrics import norm

# word -> {mood: weight}. Keys are matched after lyrics.norm() (lowercase, Arabic letters unified).
_LEX_RAW = {
    "sadness": ["sad", "sadness", "melancholy", "melancholic", "depressing", "depressed", "cry", "crying",
                "tears", "gloomy", "grief", "حزين", "حزينه", "حزن", "حزينة", "دموع", "بكاء", "كئيب", "زعلان"],
    "heartbreak": ["heartbreak", "heartbroken", "breakup", "break-up", "broken", "betrayal", "betrayed", "cheating",
                   "فراق", "خيانه", "خيانة", "جرح", "مجروح", "انفصال"],
    "longing": ["longing", "missing", "miss", "yearning", "homesick", "distance", "waiting", "حنين", "شوق",
                "اشتياق", "غربه", "غربة", "بعد", "مشتاق"],
    "nostalgia": ["nostalgia", "nostalgic", "memories", "memory", "throwback", "childhood", "old", "ذكريات",
                  "زمان", "الطفوله", "نوستالجيا"],
    "loneliness": ["lonely", "loneliness", "alone", "isolation", "isolated", "وحده", "وحدة", "وحيد", "لوحدي"],
    "love": ["love", "loving", "lover", "حب", "غرام", "عشق", "حبيب", "حبيبي", "بحبك"],
    "romance": ["romance", "romantic", "date", "valentine", "رومانسي", "رومانسيه", "رومانسية"],
    "happiness": ["happy", "happiness", "joy", "joyful", "cheerful", "feelgood", "upbeat", "sunny", "fun",
                  "فرح", "فرحان", "سعاده", "سعادة", "سعيد", "مبهج", "مبسوط"],
    "hope": ["hope", "hopeful", "optimism", "optimistic", "healing", "beginning", "امل", "أمل", "تفاؤل", "تفائل"],
    "empowerment": ["empower", "empowering", "empowerment", "confidence", "confident", "strong", "strength",
                    "motivation", "motivational", "gym", "workout", "boss", "قوه", "قوة", "ثقه", "ثقة", "تحفيز"],
    "anger": ["angry", "anger", "rage", "mad", "revenge", "furious", "غضب", "غاضب", "انتقام"],
    "party": ["party", "dance", "dancing", "club", "hype", "banger", "bangers", "celebration", "wedding",
              "حفله", "حفلة", "رقص", "ديسكو", "عرس", "مهرجان"],
    "calm": ["calm", "chill", "relax", "relaxing", "peaceful", "sleep", "study", "focus", "soft", "mellow",
             "quiet", "هادئ", "هادي", "هدوء", "راحه", "راحة", "نوم", "رايق"],
    "spiritual": ["spiritual", "faith", "god", "prayer", "religious", "worship", "روحاني", "ايمان", "إيمان",
                  "دعاء", "الله", "ديني"],
    "patriotic": ["patriotic", "homeland", "nation", "country", "وطن", "وطني", "بلادي", "الوطن"],
}
# Some words imply a bundle of moods.
_BUNDLES = {
    "sad": {"sadness": 1, "heartbreak": 0.5, "longing": 0.5, "loneliness": 0.5},
    "حزين": {"sadness": 1, "heartbreak": 0.5, "longing": 0.5, "loneliness": 0.5},
    "gym": {"empowerment": 1, "party": 0.6},
    "workout": {"empowerment": 1, "party": 0.6},
    "love": {"love": 1, "romance": 0.5},
    "romantic": {"romance": 1, "love": 0.6},
    "homeland": {"patriotic": 1, "longing": 0.5},
    "غربه": {"longing": 1, "loneliness": 0.5},
    "breakup": {"heartbreak": 1, "sadness": 0.5},
}
_LANG_RAW = {
    "ar": ["arabic", "arab", "عربي", "عربيه", "عربية", "عربى"],
    "en": ["english", "انجليزي", "إنجليزي", "انجليزيه", "إنجليزية", "انكليزي"],
    "fr": ["french", "فرنسي", "فرنساوي"], "es": ["spanish", "latin", "اسباني", "إسباني"],
    "tr": ["turkish", "تركي"], "ru": ["russian", "روسي"], "hi": ["hindi", "bollywood", "هندي"],
    "ko": ["korean", "kpop", "k-pop", "كوري"], "ja": ["japanese", "جاباني", "ياباني"],
    "fa": ["persian", "farsi", "فارسي"], "he": ["hebrew", "عبري"], "it": ["italian", "ايطالي"],
    "de": ["german", "الماني", "ألماني"], "pt": ["portuguese", "brazilian", "برتغالي"], "ur": ["urdu", "اردو"],
    "ku": ["kurdish", "كردي"],
}
_LOW = {"chill", "calm", "slow", "sleep", "study", "soft", "mellow", "quiet", "relax", "relaxing", "acoustic",
        "هادئ", "هادي", "هدوء", "نوم", "رايق"}
_HIGH = {"hype", "gym", "workout", "party", "dance", "dancing", "club", "energetic", "banger", "bangers", "run",
         "running", "رقص", "حماس", "حفله", "مهرجان"}
_SYNONYMS = {"mom": ["mother", "mom"], "mum": ["mother", "mom"], "mama": ["mother"], "mother": ["mother"],
             "dad": ["father", "dad"], "father": ["father"], "امي": ["mother"], "ام": ["mother"],
             "ابي": ["father"], "ابويا": ["father"], "night": ["night"], "drive": ["drive", "road"],
             "road": ["road", "drive"], "rain": ["rain"], "summer": ["summer"], "friends": ["friend"],
             "friend": ["friend"], "home": ["home"], "city": ["city"], "sea": ["sea", "ocean"]}
_STOP = set("""a an the and or of for to in on with about songs song tracks track music playlist list some me my
my i want give make need like around approx approximately just only that is are be please mix of from by more
than less few lots lot songs. vibe vibes feel feeling mood moody kind type style both also plus very really
اغاني أغاني اغنيه أغنية اغنيات عن في من و او أو مع على لل ال قائمه قائمة بلاي ليست حوالي تقريبا شي شوية بعض
اريد عايز عاوز ابغى ابي بدي اعطني اعملي""".split())

_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")


def _build_lex():
    lex: dict[str, dict] = {}
    for mood, words in _LEX_RAW.items():
        for w in words:
            lex.setdefault(norm(w), {})[mood] = 1.0
    for w, bundle in _BUNDLES.items():
        lex[norm(w)] = dict(bundle)
    langs = {}
    for code, words in _LANG_RAW.items():
        for w in words:
            langs[norm(w)] = code
    return lex, langs


_LEX, _LANGS = _build_lex()
_LOW_N = {norm(w) for w in _LOW}
_HIGH_N = {norm(w) for w in _HIGH}
_STOP_N = {norm(w) for w in _STOP}
_SYN_N = {norm(k): v for k, v in _SYNONYMS.items()}


def has_arabic(s: str) -> bool:
    return bool(re.search(r"[\u0600-\u06ff]", s or ""))


# A number is a playlist size only when it says so: "30 songs", "~30", "about 30", "20-30 tracks",
# "٣٠ أغنية", or a bare number on its own. "90s", "2010", "2pac" and "top 100 love songs" are words.
_COUNT_WORDS = r"(?:songs?|tracks?|tunes|أغاني|اغاني|أغنية|اغنية|اغنيه|أغنيات|اغنيات)"
_ABOUT = r"(?:~|≈|about|around|approx\.?|approximately|roughly|حوالي|حوالى|تقريبا|تقريباً)"
SIZE_RANGE = re.compile(rf"(?<![\w.])(?P<a>\d{{1,3}})\s*(?:-|to|–)\s*(?P<b>\d{{1,3}})\s*{_COUNT_WORDS}", re.I)
SIZE_RANGE_ABOUT = re.compile(rf"{_ABOUT}\s*(?P<a>\d{{1,3}})\s*(?:-|to|–)\s*(?P<b>\d{{1,3}})(?![\w])", re.I)
SIZE_COUNT = re.compile(rf"(?<![\w.])(?P<n>\d{{1,3}})\s*{_COUNT_WORDS}", re.I)
SIZE_ABOUT = re.compile(rf"{_ABOUT}\s*(?P<n>\d{{1,3}})(?![\w])", re.I)
SIZE_ONLY = re.compile(r"^(?P<n>\d{1,3})$")
_SIZE_PHRASES = [SIZE_RANGE, SIZE_RANGE_ABOUT, SIZE_COUNT, SIZE_ABOUT, SIZE_ONLY]


def parse_request(text: str, default_size: int = 30) -> dict:
    """Extract moods (weights), languages, size, energy target and theme words from a request."""
    raw = (text or "").translate(_ARABIC_DIGITS)
    size = default_size
    m = SIZE_RANGE.search(raw) or SIZE_RANGE_ABOUT.search(raw)
    if m:
        size = (int(m.group("a")) + int(m.group("b"))) // 2
    else:
        m = SIZE_COUNT.search(raw) or SIZE_ABOUT.search(raw) or SIZE_ONLY.match(raw.strip())
        if m:
            size = int(m.group("n"))
    size = max(5, min(100, size))
    words = norm(raw.replace("-", " ").replace("feel good", "feelgood").replace("broken heart", "heartbreak")).split()
    moods: dict[str, float] = {}
    langs: list[str] = []
    themes: list[str] = []
    energy = None
    low = high = 0
    for w in words:
        if w.isdigit() and len(w) <= 3:
            continue
        # Arabic prefixes: "و" (and), "ال" (the), "بال" ... try the bare form too
        variants = [w]
        if has_arabic(w):
            for p in ("وال", "بال", "لل", "ال", "و", "ب"):
                if w.startswith(p) and len(w) - len(p) >= 2:
                    variants.append(w[len(p):])
        hit = False
        for v in variants:
            if v in _LANGS:
                if _LANGS[v] not in langs:
                    langs.append(_LANGS[v])
                hit = True
                break
            if v in _LEX:
                for mood, wt in _LEX[v].items():
                    moods[mood] = max(moods.get(mood, 0), wt)
                hit = True
            if v in _LOW_N:
                low += 1
            if v in _HIGH_N:
                high += 1
            if hit:
                break
        if not hit and w not in _STOP_N and len(w) >= 3:
            for t in _SYN_N.get(w, [w]):
                if t not in themes:
                    themes.append(t)
    if low > high:
        energy = 1.8
    elif high > low:
        energy = 4.3
    return {"text": text, "moods": moods, "languages": langs, "size": size, "energy": energy,
            "themes": themes[:6], "arabic": has_arabic(text)}


def score(item: dict, intent: dict) -> tuple[float, list[str]]:
    M = item["moods"] or {}
    reasons = []
    parts, weights = [], []
    wsum = sum(intent["moods"].values())
    if wsum:
        ms = sum(w * M.get(m, 0) for m, w in intent["moods"].items()) / (3 * wsum)
        parts.append(ms)
        weights.append(0.65)
        top = sorted(((M.get(m, 0), m) for m in intent["moods"]), reverse=True)
        reasons += [{"type": "mood", "mood": m, "level": v} for v, m in top if v >= 2][:3]
    if intent["themes"]:
        hits = 0.0
        for t in intent["themes"]:
            if any(t in th for th in item["themes"]):
                hits += 1
                reasons.append({"type": "theme", "text": next(th for th in item["themes"] if t in th)})
            elif t in (item["summary"] or "").lower():
                hits += 0.6
                reasons.append({"type": "about", "text": t})
        parts.append(hits / len(intent["themes"]))
        weights.append(0.3 if wsum else 0.8)
    if intent["energy"] is not None and item["energy"]:
        parts.append(1 - abs(item["energy"] - intent["energy"]) / 4)
        weights.append(0.15)
    if not parts:
        base = 0.5
    else:
        base = sum(p * w for p, w in zip(parts, weights)) / sum(weights)
    if item["basis"] == "metadata":
        base *= 0.8
    if (item["confidence"] or 0) < 0.5:
        base *= 0.92
    return round(base, 4), reasons


def candidates(con, intent: dict, limit: int = 150, exclude=()) -> list[dict]:
    items = catalog.all_items(con, analysed_only=True)
    langs = set(intent["languages"])
    out = []
    exclude = set(exclude)
    has_signal = bool(intent["moods"] or intent["themes"])
    for it in items:
        if it["id"] in exclude:
            continue
        if langs and not (set(it["languages"][:2]) & langs):
            continue
        s, reasons = score(it, intent)
        if has_signal and s < 0.12:
            continue
        it = dict(it, score=s, reasons=reasons)
        out.append(it)
    out.sort(key=lambda x: (-x["score"], x["title"] or ""))
    return out[:limit]


def select(cands: list[dict], intent: dict) -> list[dict]:
    """Take the top ``size``; with several languages requested, keep the mix roughly balanced."""
    n = intent["size"]
    langs = intent["languages"]
    if len(langs) < 2:
        return cands[:n]
    pools = {lang: [c for c in cands if c["languages"] and c["languages"][0] == lang] for lang in langs}
    picked, seen = [], set()
    while len(picked) < n and any(pools.values()):
        for lang in langs:
            if pools[lang] and len(picked) < n:
                c = pools[lang].pop(0)
                if c["id"] not in seen:
                    picked.append(c)
                    seen.add(c["id"])
    for c in cands:  # top up from anything else that fits
        if len(picked) >= n:
            break
        if c["id"] not in seen:
            picked.append(c)
            seen.add(c["id"])
    return picked


def _arc(x: float) -> float:
    """Target energy shape 0..1: open gently, peak around 70%, resolve."""
    if x <= 0.7:
        return 0.25 + 0.75 * math.sin((x / 0.7) * math.pi / 2)
    return 1.0 - 0.55 * ((x - 0.7) / 0.3)


def order_for_flow(tracks: list[dict]) -> list[dict]:
    if len(tracks) < 3:
        return list(tracks)
    energies = [t.get("energy") or 3 for t in tracks]
    lo, hi = min(energies), max(energies)
    if hi == lo:
        hi = lo + 1
    remaining = list(tracks)
    ordered = []
    n = len(tracks)
    for i in range(n):
        target = lo + (hi - lo) * _arc(i / (n - 1))
        prev_artist = ordered[-1]["artists"][0] if ordered and ordered[-1]["artists"] else None

        def cost(t):
            c = abs((t.get("energy") or 3) - target) - 0.15 * t.get("score", 0)
            if prev_artist and t["artists"] and t["artists"][0] == prev_artist:
                c += 0.9
            return c
        best = min(remaining, key=cost)
        remaining.remove(best)
        ordered.append(best)
    return ordered


def suggest_name(intent: dict) -> str:
    text = re.sub(r"\s+", " ", (intent.get("text") or "").strip())
    text = text.translate(_ARABIC_DIGITS)
    for rx in _SIZE_PHRASES:  # drop only the size phrase; "90s", "2010" or "top 100" stay in the name
        text = rx.sub("", text)
    text = re.sub(r"\s+", " ", text).strip(" ,.-،؛:;")
    text = re.sub(r"^(a |an |some )?(playlist|songs?|tracks?|music)( of| for| with)?\s+", "", text, flags=re.I)
    text = re.sub(r"^(of|for|with)\s+", "", text, flags=re.I)
    text = re.sub(r"\s*,?\s*(around|about|approx\.?|roughly|حوالي|تقريبا)\s*$", "", text, flags=re.I).strip(" ,.-")
    if not text:
        tops = sorted(intent["moods"].items(), key=lambda kv: -kv[1])[:2]
        text = " & ".join(m for m, _ in tops) or "Undertone mix"
    if len(text) > 34:  # keep it short enough to read on a cover: prefer what it's "about"
        m = re.search(r"(?:\babout|\bon|(?<!\S)عن)\s+(.{3,})$", text, flags=re.I)
        if m:
            text = m.group(1).strip(" ,.-")
        if len(text) > 34:
            cut = text[:34].rsplit(" ", 1)[0]
            text = cut if len(cut) >= 12 else text[:34]
    text = text.strip(" ,.;:-،؛")
    if not text or text == "Undertone mix":
        return "Undertone mix"
    return text if intent.get("arabic") else text[0].upper() + text[1:]


def reason_text(r) -> str:
    """Plain-English rendering of a structured reason (CLI output)."""
    if isinstance(r, str):
        return r
    if r.get("type") == "mood":
        return f"{r['mood']} {r['level']}"
    if r.get("type") == "theme":
        return f"theme: {r['text']}"
    if r.get("type") == "about":
        return f"about: {r['text']}"
    return r.get("text", "")


def preview(con, text: str, size: int | None = None, overrides: dict | None = None) -> dict:
    intent = parse_request(text)
    if size:
        intent["size"] = max(5, min(100, int(size)))
    for k in ("languages", "moods", "themes", "energy"):
        if overrides and k in overrides and overrides[k] is not None:
            intent[k] = overrides[k]
    cands = candidates(con, intent)
    picked = order_for_flow(select(cands, intent))
    picked_ids = {p["id"] for p in picked}
    return {"intent": intent, "name": suggest_name(intent), "tracks": picked,
            "alternates": [c for c in cands if c["id"] not in picked_ids][:40], "matched": len(cands)}


# ------------------------------------------------------------- AI refinement
REFINE_SYSTEM = """You build playlists from a user's own analysed music library.
You get the user's request and candidate songs (each with a key, languages, energy 1-5, mood scores 0-3, themes and a one-line summary of what the lyrics are about).
Judge each candidate on whether its actual meaning fits the request, not on keywords. Respect a requested language mix (roughly balanced unless asked otherwise). Pick the requested number of songs if enough really fit, fewer otherwise.
Order them for flow: open gently, build to the most intense songs in the middle or late part, end on a resolving song. Avoid the same artist back to back when artists are given.
Name the playlist (in Arabic if the request is in Arabic) and write a one-line description.
Reply with JSON only: {"name": "...", "description": "...", "picks": [{"key": "c1", "reason": "short reason, max 12 words"}]}"""


def refine_schema() -> dict:
    return {"type": "object", "properties": {
        "name": {"type": "string"}, "description": {"type": "string"},
        "picks": {"type": "array", "items": {"type": "object", "properties": {
            "key": {"type": "string"}, "reason": {"type": "string"}},
            "required": ["key", "reason"], "additionalProperties": False}}},
        "required": ["name", "description", "picks"], "additionalProperties": False}


def refine(provider, text: str, cands: list[dict], size: int, send_metadata: bool = False) -> dict:
    cands = cands[:150]
    keys = {f"c{i + 1}": c for i, c in enumerate(cands)}
    rows = []
    for k, c in keys.items():
        row = {"key": k, "languages": c["languages"], "energy": c["energy"],
               "moods": {m: v for m, v in (c["moods"] or {}).items() if v}, "themes": c["themes"],
               "summary": c["summary"]}
        if send_metadata:
            row["title"] = c["title"]
            row["artists"] = c["artists"]
        rows.append(row)
    user = json.dumps({"request": text, "size": size, "moods_schema": MOODS, "candidates": rows}, ensure_ascii=False)
    comp = provider.complete(REFINE_SYSTEM, user, schema=refine_schema(), max_tokens=6000)
    data = repair_json(comp.text)
    if not isinstance(data, dict):
        raise ValueError("unexpected reply shape")
    picks, seen = [], set()
    for p in data.get("picks") or []:
        if not isinstance(p, dict):
            continue
        c = keys.get(str(p.get("key")))
        if c and c["id"] not in seen:
            seen.add(c["id"])
            why = [{"type": "ai", "text": str(p.get("reason"))[:120]}] if p.get("reason") else c.get("reasons", [])
            picks.append(dict(c, reasons=why))
    if not picks:
        raise ValueError("the model picked no valid songs")
    return {"name": str(data.get("name") or "")[:100], "description": str(data.get("description") or "")[:300],
            "tracks": picks[:max(1, size)], "usage": {"input_tokens": comp.input_tokens,
                                                      "output_tokens": comp.output_tokens}}


MOOD_COLORS = {
    "sadness": "#4d7cff", "heartbreak": "#ec3a6e", "longing": "#9b6bff", "nostalgia": "#d9a441",
    "loneliness": "#7f9db0", "love": "#ff5c8a", "romance": "#ff9fbf", "happiness": "#ffd23f",
    "hope": "#7bd88f", "empowerment": "#ff7a1a", "anger": "#ff4433", "party": "#14d4d4",
    "calm": "#8fd3c1", "spiritual": "#efe2bf", "patriotic": "#2fbf71",
}


def palette(tracks: list[dict], k: int = 4) -> list[str]:
    """Dominant mood colours of a set of tracks (for the generated cover)."""
    tot = {m: 0 for m in MOODS}
    for t in tracks:
        for m, v in (t.get("moods") or {}).items():
            if m in tot:
                tot[m] += v
    top = [m for m, v in sorted(tot.items(), key=lambda kv: -kv[1]) if v > 0][:k]
    return top or ["calm"]
