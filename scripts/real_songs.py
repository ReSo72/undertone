"""A demo library of well-known songs, for the README screenshots (make_demo_data.py --real).

Titles and artists are real; moods, themes and one-line summaries were written for the demo. Album names, lengths
and cover addresses come from Apple's public lookup when the library is made. The covers belong to their owners:
the app fetches them at run time like any Apple Music cover, and no image is kept in this repository.
There are no lyrics here: every song gets the same placeholder lines.
"""
from __future__ import annotations

import json
import random
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

LOOKUP = "https://itunes.apple.com/lookup?id={ids}&country={country}"
MARK = "[Placeholder, not the song's lyrics]"
LINES = {
    "en": ["Lyrics show up here, line by line", "Every line has its own time", "The one that is playing lights up",
           "Tap a line to jump to it", "", "This is a placeholder", "Your own songs show their words",
           "found on public lyric sites", "or in the tags of your files", "", "You can fix a line that is wrong",
           "or paste the words yourself", "They stay on your computer", "and only help to sort your songs"],
    "ar": ["تظهر الكلمات هنا سطرا بعد سطر", "لكل سطر وقته", "والسطر الذي يُغنّى الآن يضيء", "",
           "هذا نص للتوضيح فقط", "أغانيك تعرض كلماتها هنا", "من مواقع الكلمات العامة", "أو من ملفاتك", "",
           "يمكنك تصحيح أي سطر", "أو لصق الكلمات بنفسك", "تبقى الكلمات على جهازك"],
}

# Apple track id, language, title, artists, strongest mood, second mood, energy, themes, summary. Newest first.
SONGS = [
    (511074294, "en", "Take Me Home, Country Roads", "John Denver", "nostalgia", "longing", 3, "missing home,mountain roads",
     "A homesick traveller follows the road back to West Virginia."),
    (1536144704, "ar", "نسم علينا الهوى", "فيروز", "longing", "patriotic", 2, "missing home,homeland/exile",
     "Someone abroad asks the breeze to carry them back to their country."),
    (1422648513, "en", "Dancing Queen", "ABBA", "party", "nostalgia", 4, "dance floor,being young",
     "A young dancer owns the floor on a Friday night."),
    (713560979, "ar", "كيفك إنت", "فيروز", "nostalgia", "longing", 2, "an old love",
     "Meeting an old love again, and finding the feeling still there."),
    (1123076826, "en", "Fix You", "Coldplay", "hope", "sadness", 3, "comfort after loss,healing after hardship",
     "A gentle promise to help someone through their worst days."),
    (878251626, "ar", "نور العين", "عمرو دياب", "love", "party", 5, "falling in love,dance floor",
     "A bright dance song to the light of someone's eyes."),
    (1499378607, "en", "Blinding Lights", "The Weeknd", "longing", "party", 5, "night drive,missing someone",
     "A night drive through the city, driven by missing someone."),
    (880940097, "ar", "تملي معاك", "عمرو دياب", "love", "longing", 3, "devotion,long-distance love",
     "Wherever they are, the singer's heart stays with one person."),
    (202272624, "en", "Dreams", "Fleetwood Mac", "heartbreak", "calm", 3, "breaking up,freedom",
     "A calm warning to a lover who wants to leave."),
    (1447401620, "es", "Despacito", "Luis Fonsi, Daddy Yankee", "romance", "party", 4, "flirting,dance floor",
     "A slow, flirtatious dance between two people."),
    (1193701400, "en", "Perfect", "Ed Sheeran", "romance", "love", 2, "slow dancing,falling in love",
     "Two childhood sweethearts slow-dance in the dark."),
    (1566799773, "ar", "موطني", "إليسا", "patriotic", "hope", 3, "homeland,pride in hometown",
     "A stirring new take on a beloved song to the homeland."),
    (1441164589, "en", "Here Comes the Sun", "The Beatles", "hope", "happiness", 3, "new beginning,spring",
     "Relief as a long, cold winter finally ends."),
    (726378511, "fr", "La vie en rose", "Édith Piaf", "love", "romance", 2, "devotion",
     "Love makes the whole world look rosy."),
    (680576828, "ar", "زيديني عشقا", "كاظم الساهر", "love", "romance", 3, "devotion",
     "A poetic plea for ever more love."),
    (1122782283, "en", "Yellow", "Coldplay", "love", "romance", 3, "devotion",
     "A wide-eyed declaration of devotion."),
    (1440853776, "en", "Imagine", "John Lennon", "hope", "calm", 2, "peace",
     "A quiet invitation to picture a world at peace."),
    (1544491233, "en", "Rolling in the Deep", "Adele", "anger", "heartbreak", 4, "betrayal by a lover",
     "Fury at a lover who threw away something great."),
    (1544491998, "en", "Someone Like You", "Adele", "heartbreak", "sadness", 2, "an old love,letting go",
     "The singer finds an ex has settled down and wishes them well."),
    (842534673, "ar", "قارئة الفنجان", "عبد الحليم حافظ", "heartbreak", "longing", 2, "fate,lost love",
     "A fortune teller reads a sad love in a coffee cup."),
    (1440820189, "es", "Bailando", "Enrique Iglesias", "party", "romance", 5, "dance floor,falling in love",
     "Two people fall for each other while dancing."),
    (1536147530, "ar", "بحبك يا لبنان", "فيروز", "patriotic", "love", 3, "homeland,pride in hometown",
     "A declaration of love for Lebanon in hard times."),
    (726124491, "es", "Me Gustas Tú", "Manu Chao", "happiness", "love", 3, "small joys",
     "A cheerful list of things the singer likes, and one person."),
    (992389153, "ar", "لمعلم", "سعد لمجرد", "party", "happiness", 5, "dance floor",
     "A colourful dance hit full of swagger."),
    (366434588, "ar", "لبنان يا قطعة سما", "وديع الصافي", "patriotic", "longing", 3, "homeland,pride in hometown",
     "A hymn to Lebanon as a piece of heaven on earth."),
    (1443712032, "ar", "يا الرايح", "رشيد طه", "longing", "nostalgia", 4, "missing home,homeland/exile",
     "A warning to someone leaving that travellers end up longing for home."),
    (947059829, "en", "Skinny Love", "Bon Iver", "heartbreak", "loneliness", 2, "love running out",
     "A raw goodbye to a love that has worn thin."),
    (79565507, "en", "Fast Car", "Tracy Chapman", "hope", "sadness", 3, "escape,new beginning",
     "A young woman dreams of driving away from poverty."),
    (770067887, "ar", "بتونس بيك", "وردة", "love", "happiness", 3, "devotion",
     "Company, comfort and love found in one person."),
    (713933094, "ar", "آه ونص", "نانسي عجرم", "happiness", "romance", 4, "flirting",
     "A playful, teasing tune about a stubborn sweetheart."),
    (6816971854, "ar", "أمي", "مارسيل خليفة", "longing", "love", 1, "missing mother,missing home",
     "A son far away longs for his mother and her cooking."),
    (1439420809, "ar", "أنت عمري", "أم كلثوم", "love", "romance", 3, "devotion",
     "Life only truly began when love arrived."),
    (943946671, "en", "Uptown Funk", "Mark Ronson", "party", "happiness", 5, "night out,dance floor",
     "A swaggering funk party about looking good."),
    (610187010, "en", "All I Want", "Kodaline", "heartbreak", "longing", 2, "lost love,unanswered calls",
     "Someone left behind wishes to see their love once more."),
    (693226464, "en", "Titanium", "David Guetta", "empowerment", "party", 5, "self-belief,resilience",
     "Criticism bounces off someone who refuses to break."),
    (1544494392, "en", "Hello", "Adele", "sadness", "longing", 3, "regret,an old love",
     "A call across the years to apologise to an old love."),
    (1450695739, "en", "bad guy", "Billie Eilish", "empowerment", "party", 4, "playful menace",
     "A sly tease about who is really the tough one."),
    (1425259894, "en", "California Dreamin'", "The Mamas & The Papas", "longing", "nostalgia", 3, "missing home,winter blues",
     "On a grey winter day the singer dreams of warm California."),
    (1193701328, "en", "Castle on the Hill", "Ed Sheeran", "nostalgia", "longing", 4, "missing home,childhood friends",
     "Driving back to the hometown stirs up memories of growing up there."),
    (1122773680, "en", "Viva la Vida", "Coldplay", "nostalgia", "empowerment", 4, "lost power",
     "A fallen king remembers when he ruled."),
    (464446141, "en", "Stronger (What Doesn't Kill You)", "Kelly Clarkson", "empowerment", "anger", 5, "self-belief,after a breakup",
     "A breakup turns into proof of strength."),
    (903037731, "ar", "بشرة خير", "حسين الجسمي", "patriotic", "party", 5, "pride in hometown,celebration",
     "A festive call to take part, greeting Egypt town by town."),
    (203709448, "en", "My Hometown", "Bruce Springsteen", "nostalgia", "longing", 2, "hometown streets,missing home",
     "Memories of a hometown as its shops and jobs fade away."),
    (693789044, "en", "I'm Gonna Be (500 Miles)", "The Proclaimers", "love", "happiness", 5, "devotion,coming home",
     "A promise to walk any distance to be with someone."),
    (254685026, "en", "Eye of the Tiger", "Survivor", "empowerment", "hope", 5, "gym motivation,self-belief",
     "A fighter's anthem about getting back up."),
    (499332705, "tr", "Şımarık", "Tarkan", "party", "romance", 5, "flirting",
     "A playful complaint about a spoiled sweetheart."),
    (335438967, "ar", "يا نبي سلام عليك", "ماهر زين", "spiritual", "love", 2, "faith in god,gratitude",
     "A gentle song of praise and greeting to the Prophet."),
    (1467438677, "en", "Homeward Bound", "Simon & Garfunkel", "longing", "loneliness", 2, "missing home,life on tour",
     "A touring singer sits in a station and wishes the next train led home."),
    (769936740, "ar", "مشاعر", "شيرين", "sadness", "love", 2, "mixed feelings",
     "All the feelings that come and go with love."),
    (1434849680, "en", "Homesick", "Dua Lipa", "longing", "love", 1, "missing home,long-distance love",
     "Fame feels far away from the person who feels like home."),
    (1046187586, "en", "Hallelujah", "Jeff Buckley", "spiritual", "sadness", 1, "faith and doubt",
     "A hushed reflection on love, faith and doubt."),
    (1444872841, "fr", "Alors on danse", "Stromae", "party", "sadness", 4, "everyday worries,dance floor",
     "Work, debts and problems, so people dance."),
    (1621070676, "ar", "داري يا قلبي", "حمزة نمرة", "sadness", "loneliness", 2, "hidden sorrow,growing older",
     "A tired heart hides its sadness as people drift away."),
    (571977598, "en", "Weightless", "Marconi Union", "calm", "spiritual", 1, "sleep,study focus",
     "A slow ambient piece made for relaxing."),
    (1079234234, "en", "Coming Home", "Leon Bridges", "love", "longing", 2, "missing home,devotion",
     "A warm soul song about wanting to come home to one person."),
    (1441164805, "en", "Yesterday", "The Beatles", "sadness", "nostalgia", 1, "regret,lost love",
     "Someone looks back at the day before love went away."),
    (330307101, "en", "The House That Built Me", "Miranda Lambert", "nostalgia", "longing", 2, "missing home,childhood house",
     "A grown woman visits her childhood house to find herself again."),
    (863835363, "en", "Happy", "Pharrell Williams", "happiness", "party", 5, "celebration",
     "Pure joy that nobody can bring down."),
    (843314763, "ar", "سواح", "عبد الحليم حافظ", "longing", "loneliness", 3, "wandering far away,missing home",
     "A wanderer far from home asks travellers for news of a loved one."),
    (668403671, "en", "Home", "Michael Bublé", "longing", "love", 2, "missing home,long-distance love",
     "Surrounded by people in far cities, the singer only wants to go home."),
    (1354539192, "ar", "يا طبطب ودلع", "نانسي عجرم", "happiness", "love", 4, "flirting",
     "A cheeky complaint about a sulking lover."),
    (668743167, "es", "Vivir Mi Vida", "Marc Anthony", "happiness", "empowerment", 5, "celebration",
     "Laugh, dance and live life as it comes."),
    (1440830407, "fr", "Dernière danse", "Indila", "sadness", "loneliness", 3, "pain in a big city",
     "A hurt woman dances through Paris to forget."),
    (1022164261, "en", "Riptide", "Vance Joy", "romance", "happiness", 4, "falling in love",
     "A quirky, nervous crush set to a ukulele."),
    (499334149, "tr", "Kuzu Kuzu", "Tarkan", "love", "heartbreak", 3, "making up",
     "Someone comes back, meek as a lamb, to ask for another chance."),
    (1150159755, "en", "Good as Hell", "Lizzo", "empowerment", "happiness", 4, "self-belief,friendship",
     "A friend's pep talk about knowing your worth."),
    (959356281, "ar", "كن أنت", "حمود الخضر", "empowerment", "hope", 4, "self-belief",
     "Stop imitating others: being yourself is beautiful."),
]


def lookup() -> dict[int, dict]:
    """Album, length and cover address of every song, by Apple track id (no store has them all)."""
    found: dict[int, dict] = {}
    ids = ",".join(str(s[0]) for s in SONGS)
    for country in ("us", "ae"):
        with urllib.request.urlopen(LOOKUP.format(ids=ids, country=country), timeout=30) as r:
            for x in json.load(r)["results"]:
                found.setdefault(x.get("trackId"), x)
    return found


def fill(con, rng: random.Random, now: float, rid, lrc_text) -> dict[str, list[str]]:
    """Write the songs, covers, placeholder lyrics and analysis; returns the track ids by strongest mood."""
    from undertone import analysis, art, storage
    info = lookup()
    by_mood: dict[str, list[str]] = {}
    covers: list[str] = []
    for i, (apple_id, lang, title, artists, mood, second, energy, themes, summary) in enumerate(SONGS):
        x = info.get(apple_id, {})
        names = artists.split(", ")
        added = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - i * 86400 * 1.7))
        ms = x.get("trackTimeMillis") or 210_000
        album = x.get("collectionName") or title
        source = {5: "youtube", 8: "local", 10: "lastfm"}.get(i % 11, "spotify")
        if source == "spotify":
            tid = rid(rng)
            storage.upsert_track(con, {"id": tid, "uri": f"spotify:track:{tid}", "name": title,
                                       "artists": [{"name": a} for a in names], "album": {"name": album},
                                       "duration_ms": ms, "explicit": False, "external_ids": {}}, added)
        else:
            sid = rid(rng)[:11]
            tid = storage.upsert_source_track(
                con, source, sid, title=title, artists=names, album=album, duration_ms=ms, added_at=added,
                url=f"https://music.youtube.com/watch?v={sid}" if source == "youtube" else None,
                path=f"/home/demo/Music/{names[0]}/{title}.flac" if source == "local" else None)
        cover = x.get("artworkUrl100")
        if cover:
            big, small = (cover.replace("100x100", size) for size in ("600x600", "200x200"))
            storage.set_art(con, tid, big, small)
            covers += [big, small]
        if title == "Weightless":
            storage.save_lyrics(con, tid, "instrumental", "lrclib", None)
        elif i % 23 == 22:
            storage.save_lyrics(con, tid, "not_found", None, None)
        else:
            lines = LINES["ar" if lang == "ar" else "en"]
            timed = i < 6 or i % 4 == 0
            storage.save_lyrics(con, tid, "found", "local-tag" if source == "local" else "lrclib",
                                MARK + "\n" + "\n".join(lines), 1 if timed else 0,
                                lrc=lrc_text(lines, rng) if timed else None)
        by_mood.setdefault(mood, []).append(tid)
        if i % 12 == 11:  # a few left unanalysed, so Status has work to show
            continue
        moods = {m: 0 for m in analysis.MOODS}
        moods.update({mood: 3, second: 2})
        analysis.store(con, analysis.validate_analysis({
            "id": tid, "languages": [lang], "moods": moods, "themes": themes.split(","), "summary": summary,
            "energy": energy, "basis": "lyrics", "confidence": round(rng.uniform(0.75, 0.95), 2)}),
            "anthropic", "claude-sonnet-5-5")
    con.commit()
    with ThreadPoolExecutor(6) as pool:  # fill the app's own cover cache, so screenshots don't race the downloads
        list(pool.map(art.cached, covers))
    return by_mood
