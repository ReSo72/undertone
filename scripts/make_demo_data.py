"""Generate a synthetic demo library (fake artists, invented titles and lines).

Used for UI development and tests. Nothing here comes from a real library or, without
--real, from real songs.

    python scripts/make_demo_data.py demo-data [--multi] [--covers] [--lrc]   # then: UNDERTONE_DATA=demo-data undertone web
    --multi adds songs from YouTube Music, local files and Last.fm plus placeholder connections.
    --covers gives most songs a generated abstract cover (scripts/demo_covers.py; no real artwork).
    --lrc gives some songs (English and Arabic) made-up time-synced lyrics.
    --real uses well-known songs with their real covers instead (scripts/real_songs.py; needs the internet).
        The README screenshots are made with --multi --real. Lyrics stay placeholders.
"""
from __future__ import annotations

import json
import os
import random
import string
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

ARTISTS = {
    "en": ["Nadia Calder", "The Paper Lanterns", "Kite Theory", "Hollow Pines", "June Harrow", "Cobalt Avenue",
           "Sami & the Night Bus", "Wren Okafor", "Glass Harbour", "Mira Stone"],
    "ar": ["ليال", "طارق نصر", "فرقة المدينة", "Yusuf Haddad", "Rana Farah", "Omar Saleh", "سلمى عادل"],
    "es": ["Marisol Vega", "Los Faros"], "fr": ["Les Dimanches", "Élise Marchand"], "tr": ["Deniz Aksoy"],
}
TITLES = {
    "sadness": ["Paper Boats in the Rain", "Grey Morning", "The Last Light On", "Static", "Empty Chairs"],
    "heartbreak": ["Keys on the Table", "You Kept the Records", "Second Ring", "Glass Promise"],
    "longing": ["Postcards from Nowhere", "Far Shore", "Wait for the Ferry", "Northbound"],
    "nostalgia": ["Summer of the Old Car", "Cassette Weather", "Back Then", "Polaroid Kids"],
    "loneliness": ["Table for One", "Night Shift", "Echo Room", "Satellite"],
    "love": ["Your Name in the Window", "Small Hours", "Gold Thread", "Stay Here"],
    "romance": ["Slow Dance in the Kitchen", "Candle Season", "Under the Awning"],
    "happiness": ["Sunday Bikes", "Lemon Light", "Good News Song", "Jump the Puddles"],
    "hope": ["After the Storm", "First Train Out", "Green Again", "Open Road"],
    "empowerment": ["Stand Tall", "Iron Lung", "No Permission", "Run It Back"],
    "anger": ["Burn the Map", "Red Line", "Not Sorry"],
    "party": ["Midnight Parade", "Neon Rooftop", "Bass in the Floor", "All Night Bus"],
    "calm": ["Low Tide", "Tea and Rain", "Soft Focus", "Lantern Walk"],
    "spiritual": ["Morning Prayer", "Lighthouse Hymn", "Quiet Grace"],
    "patriotic": ["Olive Hills", "Home Ground", "River of Our Town"],
}
AR_TITLES = {
    "sadness": ["مطر على الشباك", "آخر الليل"], "longing": ["شوق المسافر", "رسالة من بعيد"],
    "love": ["عيونك وطني", "قلبي معاك"], "heartbreak": ["وعد مكسور", "مفتاح على الطاولة"],
    "nostalgia": ["أيام زمان", "شارعنا القديم"], "patriotic": ["تراب البلاد", "يا بلادي"],
    "happiness": ["صباح الخير يا دنيا", "فرحة العيد"], "calm": ["هدوء البحر"], "party": ["ليلة العرس"],
    "spiritual": ["دعاء الفجر"], "loneliness": ["وحدي في المدينة"], "hope": ["بكرة أحلى"],
}
THEMES = {
    "sadness": ["grief after loss", "rainy city", "quiet sorrow"],
    "heartbreak": ["betrayal by a lover", "moving out", "unanswered calls"],
    "longing": ["missing home", "long-distance love", "waiting at the harbour"],
    "nostalgia": ["childhood summers", "old friends", "hometown streets"],
    "loneliness": ["night shift", "isolation in a big city"],
    "love": ["devotion", "falling in love", "missing mother"],
    "romance": ["first date", "slow dancing"],
    "happiness": ["weekend freedom", "celebrating friends"],
    "hope": ["new beginning", "healing after hardship"],
    "empowerment": ["self-belief", "gym motivation", "standing up for yourself"],
    "anger": ["revenge", "injustice"],
    "party": ["night out", "wedding celebration", "dance floor"],
    "calm": ["slow morning", "sea breeze", "study focus"],
    "spiritual": ["faith in god", "gratitude"],
    "patriotic": ["homeland/exile", "pride in hometown"],
}
SUMMARY = {
    "sadness": "A quiet song about carrying grief through an ordinary rainy week.",
    "heartbreak": "The narrator packs up a shared flat after being lied to.",
    "longing": "Someone far from home counts the days until the ferry back.",
    "nostalgia": "A fond look back at summers spent with old friends.",
    "loneliness": "A night worker drifts through an empty city alone.",
    "love": "A tender declaration to someone who makes every place feel like home.",
    "romance": "Two people slow-dance in a tiny kitchen after midnight.",
    "happiness": "An easy, sunny celebration of a free Sunday.",
    "hope": "After a hard year, the singer finally sees things turning green again.",
    "empowerment": "A refusal to ask anyone's permission to take up space.",
    "anger": "A furious kiss-off to someone who broke every promise.",
    "party": "A rooftop party that refuses to end before sunrise.",
    "calm": "A slow, unhurried walk by the sea with nothing to prove.",
    "spiritual": "A thankful prayer whispered at dawn.",
    "patriotic": "A love letter to the hills and olive trees of home.",
}
LINES_EN = ["I left the porch light on for no one", "the radio hums a song we never finished",
            "count the boats until the harbour sleeps", "we were louder than the summer",
            "hold the line, the morning's coming", "your coat still hangs behind the door"]
LINES_AR = ["تركت الضوء مضاء لمن لا يأتي", "على الشباك مطر وذكرى", "يا بحر خذني لبلادي",
            "قلبي يعدّ الأيام", "ضحكتك صباح العيد", "الليل طويل والمدينة نايمة"]
ENERGY = {"sadness": 2, "heartbreak": 2, "longing": 2, "nostalgia": 3, "loneliness": 2, "love": 3, "romance": 2,
          "happiness": 4, "hope": 3, "empowerment": 4, "anger": 4, "party": 5, "calm": 1, "spiritual": 2,
          "patriotic": 3}
SECONDARY = {"sadness": ["loneliness", "longing", "heartbreak"], "heartbreak": ["sadness", "anger"],
             "longing": ["nostalgia", "sadness", "love"], "nostalgia": ["longing", "happiness"],
             "loneliness": ["sadness", "longing"], "love": ["romance", "longing", "happiness"],
             "romance": ["love", "calm"], "happiness": ["party", "hope"], "hope": ["empowerment", "happiness"],
             "empowerment": ["hope", "anger", "party"], "anger": ["empowerment", "heartbreak"],
             "party": ["happiness", "empowerment"], "calm": ["hope", "spiritual"], "spiritual": ["calm", "hope"],
             "patriotic": ["longing", "nostalgia"]}


def rid(rng):
    return "".join(rng.choice(string.ascii_letters + string.digits) for _ in range(22))


def add_other_platforms(con, rng, invented: bool = True):
    """Demo-only: the same songs on YouTube Music, YouTube-only songs, local files and Last.fm loves."""
    from undertone import analysis, storage
    rows = con.execute("SELECT id, name, artists, duration_ms FROM tracks").fetchall()
    for r in rows[::4]:  # every 4th Spotify song is also liked on YouTube Music (merged in the library)
        a = json.loads(r["artists"])
        vid = "".join(rng.choice(string.ascii_letters + string.digits + "_-") for _ in range(11))
        storage.upsert_source_track(con, "youtube", vid, title=r["name"], artists=a,
                                    duration_ms=(r["duration_ms"] or 0) + rng.randint(-1500, 1500),
                                    url=f"https://music.youtube.com/watch?v={vid}")
    for r in rows[1::9]:  # some are also files in the music folder
        a = json.loads(r["artists"])
        storage.upsert_source_track(con, "local", rid(rng)[:16], title=r["name"], artists=a, duration_ms=r["duration_ms"],
                                    path=f"/home/demo/Music/{a[0]}/{r['name']}.flac")
    extra = [("youtube", "Harbour Lights", "Glass Harbour", "longing"), ("youtube", "Static Bloom", "Mira Stone", "hope"),
             ("youtube", "ليالي الصيف", "ليال", "nostalgia"), ("local", "Basement Tapes", "Hollow Pines", "nostalgia"),
             ("local", "Night Bus Home", "Sami & the Night Bus", "loneliness"), ("lastfm", "Paper Kites", "Wren Okafor", "happiness"),
             ("lastfm", "Little Rooms", "June Harrow", "calm")]
    for src, title, artist, mood in extra if invented else ():
        sid = rid(rng)[:11]
        tid = storage.upsert_source_track(con, src, sid, title=title, artists=[artist], duration_ms=rng.randint(150, 280) * 1000,
                                          url=f"https://music.youtube.com/watch?v={sid}" if src == "youtube" else None,
                                          path=f"/home/demo/Music/{artist}/{title}.flac" if src == "local" else None)
        storage.save_lyrics(con, tid, "found", "local-tag" if src == "local" else "lrclib",
                            "[Synthetic demo lyrics]\n" + "\n".join(rng.sample(LINES_EN, 4)))
        moods = {m: 0 for m in analysis.MOODS}
        moods[mood] = 3
        analysis.store(con, analysis.validate_analysis({"id": tid, "languages": ["ar" if "ل" in title else "en"], "moods": moods,
                                                        "themes": rng.sample(THEMES[mood], 2), "summary": SUMMARY[mood],
                                                        "energy": ENERGY[mood], "basis": "lyrics", "confidence": 0.8}),
                       "anthropic", "claude-sonnet-5-5")
    con.commit()


# Made-up synced lyrics (invented lines, nothing from real songs).
LRC_EN = [["Streetlights hum the hour we used to keep", "I fold the map along the river line",
           "every window holds a little rain", "and I can't tell the harbour from the sky", "",
           "So I wait, I wait for the ferry light", "counting boats until the water sleeps",
           "if you call, I'll leave the porch light on", "the radio still hums our half a song", "",
           "Paper boats are sailing down the drain", "carry what I never said out loud",
           "so I wait, I wait for the ferry light", "and the morning finds me waiting still"],
          ["Coffee on the sill and the city's slow", "I wrote your name in the window frost",
           "we were louder than the summer then", "now the quiet keeps me company", "",
           "Hold the line, the morning's coming", "hold the line, it's almost gold",
           "every street I walk still knows you", "every song still finds the road", "",
           "Turn the key and let the engine run", "we can be the last ones on the bridge",
           "hold the line, the morning's coming", "and the light comes back again"]]
LRC_AR = [["على الشباك مطر وذكرى", "والليل طويل والمدينة نايمة", "تركت الضوء مضاء لمن لا يأتي",
           "وقلبي يعدّ الأيام", "", "يا بحر خذني لبلادي", "خذني لشارعنا القديم",
           "هناك ضحكتك صباح العيد", "وهناك الشمس تعرف اسمي", "",
           "رسالة من بعيد في جيبي", "أقرأها كل مساء", "يا بحر خذني لبلادي", "وخلّي المطر يغنّي"]]


def lrc_text(lines: list[str], rng) -> str:
    t = rng.randint(9, 16) * 1000
    out = []
    for ln in lines:
        out.append(f"[{t // 60000:02d}:{t // 1000 % 60:02d}.{t % 1000 // 10:02d}]{ln}")
        t += (rng.randint(6, 11) if ln else rng.randint(9, 15)) * 1000 + rng.randint(0, 99) * 10
    return "\n".join(out)


def add_synced_lyrics(con, seed: int):
    """Demo-only: made-up synced lyrics for the newest songs, the newest Arabic songs and about a quarter of
    the rest (with plain lyrics found), so the song page shows the timed view."""
    from undertone import lyrics, storage
    rng = random.Random(seed * 31 + 1)
    rows = con.execute("SELECT t.id, t.name FROM tracks t JOIN lyrics l ON l.track_id=t.id "
                       "WHERE l.status='found' ORDER BY t.added_at DESC").fetchall()
    is_ar = lambda name: any("\u0600" <= ch <= "\u06ff" for ch in name)
    pick = [r for r in rows if not is_ar(r["name"])][:3] + [r for r in rows if is_ar(r["name"])][:3]
    pick += [r for r in rows if r not in pick and rng.random() < 0.25]
    for i, r in enumerate(pick):
        lines = LRC_AR[0] if is_ar(r["name"]) else LRC_EN[i % len(LRC_EN)]
        lrc = lrc_text(lines, rng)
        storage.save_lyrics(con, r["id"], "found", "lrclib", "[Synthetic demo lyrics]\n" + lyrics.lrc_to_plain(lrc), 1, lrc=lrc)
    con.commit()
    return len(pick)


def add_covers(con, seed: int, share: float = 0.88):
    """Demo-only: generated abstract covers (stored like local-file art, so /api/art serves them)."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import demo_covers
    from undertone import art, storage
    rng = random.Random(seed * 17 + 5)
    rows = con.execute("SELECT t.id, an.moods FROM tracks t LEFT JOIN analysis an ON an.track_id=t.id").fetchall()
    n = 0
    for r in rows:
        if rng.random() > share:  # a few keep the mood swatch, like songs without a cover
            continue
        moods = json.loads(r["moods"]) if r["moods"] else {}
        top = [m for m, v in sorted(moods.items(), key=lambda kv: -kv[1]) if v] or [rng.choice(list(TITLES))]
        s = rng.randrange(1 << 30)
        big = art.store_local(demo_covers.render(300, top[:2], s))
        small = art.store_local(demo_covers.render(64, top[:2], s))
        storage.set_art(con, r["id"], big, small)
        n += 1
    con.commit()
    return n


def demo_connections(data_dir: Path):
    """Placeholder 'connected' states for screenshots. Fake values; nothing ever calls these services."""
    from undertone import config, keystore
    (data_dir / "tokens").mkdir(parents=True, exist_ok=True)
    config.save_json(data_dir / "tokens" / "youtube.json", {"access_token": "demo", "refresh_token": "demo",
                                                            "expires_at": 4102444800}, private=True)
    config.save_json(config.token_path(), {"access_token": "demo", "refresh_token": "demo", "expires_at": 4102444800,
                                           "scope": "ugc-image-upload"}, private=True)
    (data_dir / "Music").mkdir(exist_ok=True)
    keystore.set_key("source:lastfm", "0" * 32, "https://ws.audioscrobbler.com/2.0/")
    config.update_settings({"sources": {"youtube": {"client_id": "demo-client.apps.googleusercontent.com"},
                                        "local": {"folder": str((data_dir / "Music").resolve())},
                                        "lastfm": {"username": "demo-listener"}}})


def main(out_dir: str, n: int = 160, seed: int = 7, multi: bool = False, covers: bool = False, lrc: bool = False,
         real: bool = False):
    os.environ["UNDERTONE_DATA"] = str(Path(out_dir).resolve())
    from undertone import analysis, config, storage
    db = config.db_path()
    if db.exists():
        db.unlink()
    storage.reset_init_cache()
    con = storage.connect()
    rng = random.Random(seed)
    moods_list = list(TITLES)
    now = time.time()
    lang_weights = [("en", 0.52), ("ar", 0.3), ("es", 0.07), ("fr", 0.06), ("tr", 0.05)]
    used = set()
    by_mood = {}
    if real:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import real_songs
        n = len(real_songs.SONGS)
        by_mood = real_songs.fill(con, rng, now, rid, lrc_text)
    for i in range(0 if real else n):
        lang = rng.choices([l for l, _ in lang_weights], [w for _, w in lang_weights])[0]
        main_mood = rng.choice(moods_list)
        artist = rng.choice(ARTISTS[lang])
        if lang == "ar" and main_mood in AR_TITLES and rng.random() < 0.7:
            title = rng.choice(AR_TITLES[main_mood])
        else:
            title = rng.choice(TITLES[main_mood])
        if rng.random() < 0.2:
            title += rng.choice([" (Live)", " - Acoustic", " (feat. Kite Theory)"])
        base_title, n_dup = title, 2
        while (artist, title.split(" (")[0].split(" - ")[0]) in used:  # one song per (artist, title)
            title = f"{base_title.split(' (')[0].split(' - ')[0]} {['II', 'III', 'IV', 'V', 'VI', 'VII'][min(n_dup - 2, 5)]}" \
                    + (f" {n_dup}" if n_dup > 7 else "")
            n_dup += 1
        used.add((artist, title.split(" (")[0].split(" - ")[0]))
        tid = rid(rng)
        dur = rng.randint(150, 290) * 1000
        added = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - i * 86400 * rng.uniform(0.4, 3)))
        storage.upsert_track(con, {"id": tid, "uri": f"spotify:track:{tid}", "name": title,
                                   "artists": [{"name": artist}], "album": {"name": f"{title.split(' (')[0]} EP"},
                                   "duration_ms": dur, "explicit": False, "external_ids": {}}, added)
        r = rng.random()
        if r < 0.04:
            storage.save_lyrics(con, tid, "not_found", None, None)
        elif r < 0.06:
            storage.save_lyrics(con, tid, "instrumental", "lrclib", None)
        else:
            pool = LINES_AR if lang == "ar" else LINES_EN
            lines = rng.sample(pool, 4)
            text = "\n".join(lines[:2]) + "\n\n" + "\n".join(lines[2:]) + "\n\n" + lines[0]
            storage.save_lyrics(con, tid, "found", rng.choice(["lrclib", "lrclib", "ytmusic"]),
                                "[Synthetic demo lyrics]\n" + text, 0)
        if rng.random() < 0.9:  # ~10% left unanalysed so the dashboard has work to show
            moods = {m: 0 for m in analysis.MOODS}
            moods[main_mood] = 3
            for m in rng.sample(SECONDARY[main_mood], k=min(2, len(SECONDARY[main_mood]))):
                moods[m] = rng.choice([1, 2, 2])
            langs = [lang] + (["en"] if lang != "en" and rng.random() < 0.15 else [])
            v = analysis.validate_analysis({
                "id": tid, "languages": langs, "moods": moods,
                "themes": rng.sample(THEMES[main_mood], k=min(2, len(THEMES[main_mood]))),
                "summary": SUMMARY[main_mood], "energy": max(1, min(5, ENERGY[main_mood] + rng.choice([-1, 0, 0, 1]))),
                "basis": "lyrics" if r >= 0.06 else "metadata", "confidence": round(rng.uniform(0.6, 0.95), 2)})
            analysis.store(con, v, "anthropic", "claude-sonnet-5-5")
    con.commit()
    ids = [r["id"] for r in con.execute("SELECT id FROM tracks LIMIT 24")]
    for name, prompt, colors, days in (("Rainy ferry home", "arabic and english songs about missing home, 24",
                                        ["longing", "sadness", "nostalgia"], 2),
                                       ("Rooftop until sunrise", "party songs for a rooftop night, high energy",
                                        ["party", "happiness", "empowerment"], 9)):
        con.execute("INSERT INTO playlists(spotify_id,name,description,prompt,track_ids,url,public,cover_set,colors,"
                    "created_at) VALUES(?,?,?,?,?,?,0,1,?,?)",
                    (rid(rng), name, "Made with undertone", prompt, json.dumps([t for m in colors for t in by_mood.get(m, [])][:18] or ids[:18]),
                     "https://open.spotify.com/", json.dumps(colors), now - days * 86400))
    con.commit()
    config.save_settings({"client_id": "0" * 32, "onboarded": True, "provider": "anthropic"})
    if multi:
        add_other_platforms(con, rng, invented=not real)
        demo_connections(config.data_dir())
    if lrc and not real:
        add_synced_lyrics(con, seed)
    if covers and not real:
        add_covers(con, seed)
    print(f"demo library with {n} songs written to {config.data_dir()}" + (" (several platforms)" if multi else ""))


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    main(args[0] if args else "demo-data", multi="--multi" in sys.argv, covers="--covers" in sys.argv,
         lrc="--lrc" in sys.argv, real="--real" in sys.argv)
