import json

from undertone import builder, catalog, storage
from undertone.providers.base import Completion, Provider, ProviderSpec


def test_parse_request_english():
    it = builder.parse_request("Arabic and English sad songs about my mom, around 25")
    assert it["languages"] == ["ar", "en"]
    assert it["moods"]["sadness"] == 1 and it["moods"]["heartbreak"] == 0.5
    assert it["size"] == 25
    assert "mother" in it["themes"]


def test_parse_request_arabic_with_arabic_digits():
    it = builder.parse_request("أغاني عربية حزينة عن الفراق، ٢٠ أغنية")
    assert it["languages"] == ["ar"]
    assert it["moods"]["sadness"] == 1 and it["moods"]["heartbreak"] == 1
    assert it["size"] == 20 and it["arabic"]


def test_parse_request_energy_and_range():
    assert builder.parse_request("chill songs to study")["energy"] < 3
    assert builder.parse_request("gym hype 30-40 songs")["energy"] > 3
    assert builder.parse_request("gym hype 30-40 songs")["size"] == 35
    assert builder.parse_request("songs", default_size=30)["size"] == 30


def test_catalog_filters(demo):
    con = storage.connect()
    items, total = catalog.query(con, langs=["ar"], status="analysed")
    assert total > 0 and all("ar" in it["languages"] for it in items)
    sad, _ = catalog.query(con, moods={"sadness": 3})
    assert sad and all(it["moods"]["sadness"] >= 3 for it in sad)
    anym, n_any = catalog.query(con, moods={"sadness": 3, "party": 3}, any_mood=True)
    _, n_all = catalog.query(con, moods={"sadness": 3, "party": 3})
    assert n_any >= len(sad) and n_all <= n_any
    e, _ = catalog.query(con, energy_min=4, status="analysed")
    assert all(it["energy"] >= 4 for it in e)
    page, tot = catalog.query(con, limit=10, offset=5)
    assert len(page) == 10 and tot >= 100
    unan, _ = catalog.query(con, status="unanalysed")
    assert unan and not any(it["analysed"] for it in unan)
    f = catalog.facets(con)
    assert f["languages"][0][1] >= f["languages"][-1][1] and set(f["moods"]) == set(builder.MOOD_COLORS)


def test_library_items_never_include_lyrics(demo):
    con = storage.connect()
    items, _ = catalog.query(con, limit=5)
    assert all("lyrics" not in it for it in items)
    assert catalog.detail(con, items[0]["id"])["spotify_url"].startswith("https://open.spotify.com/track/")


def test_candidates_respect_language_and_balance(demo):
    con = storage.connect()
    intent = builder.parse_request("arabic and english songs about missing home, 12 songs")
    cands = builder.candidates(con, intent)
    assert cands and all(set(c["languages"][:2]) & {"ar", "en"} for c in cands)
    picked = builder.select(cands, intent)
    langs = [c["languages"][0] for c in picked]
    assert len(picked) == 12 and abs(langs.count("ar") - langs.count("en")) <= 2
    assert picked[0]["reasons"]


def test_order_for_flow_arc_and_artists():
    tracks = [{"id": str(i), "energy": e, "artists": [a], "score": 0.5}
              for i, (e, a) in enumerate([(5, "A"), (1, "A"), (3, "B"), (4, "C"), (2, "D"), (5, "E"), (1, "F"), (3, "G")])]
    out = builder.order_for_flow(tracks)
    assert sorted(t["id"] for t in out) == sorted(t["id"] for t in tracks)
    energies = [t["energy"] for t in out]
    assert energies[0] <= 2 and max(energies) in energies[3:7] and energies[-1] < max(energies)
    assert all(out[i]["artists"] != out[i + 1]["artists"] for i in range(len(out) - 1))


def test_preview_and_name(demo):
    con = storage.connect()
    res = builder.preview(con, "Arabic and English songs about missing home, 10 songs")
    assert len(res["tracks"]) == 10 and res["name"] == "Missing home"
    assert not set(t["id"] for t in res["tracks"]) & set(a["id"] for a in res["alternates"])
    assert builder.palette(res["tracks"])


class RefineFake(Provider):
    def __init__(self, reply):
        super().__init__(ProviderSpec("fake", "Fake", "fake", needs_key=False, default_model="m"), {}, None)
        self.reply = reply
        self.sent = None

    def _complete(self, system, user, *, schema, max_tokens):
        self.sent = json.loads(user)
        return Completion(self.reply, 1, 1)


def test_refine_validates_keys_and_hides_titles(demo):
    con = storage.connect()
    intent = builder.parse_request("sad songs")
    cands = builder.candidates(con, intent)
    reply = json.dumps({"name": "Rain", "description": "d", "picks": [
        {"key": "c2", "reason": "grief"}, {"key": "c999", "reason": "made up"}, {"key": "c2", "reason": "dup"},
        {"key": "c1", "reason": "loss"}]})
    p = RefineFake(reply)
    r = builder.refine(p, "sad songs", cands, 5, send_metadata=False)
    assert [t["id"] for t in r["tracks"]] == [cands[1]["id"], cands[0]["id"]]
    assert r["tracks"][0]["reasons"] == [{"type": "ai", "text": "grief"}] and r["name"] == "Rain"
    assert builder.reason_text(r["tracks"][0]["reasons"][0]) == "grief"
    assert "title" not in p.sent["candidates"][0] and "artists" not in p.sent["candidates"][0]
    r2 = builder.refine(RefineFake(reply), "sad songs", cands, 5, send_metadata=True)
    assert r2["tracks"]
