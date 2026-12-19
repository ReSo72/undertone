"""Synced lyrics: LRC parsing, source selection (LRCLIB -> NetEase -> YouTube Music -> lyrics.ovh), strict
matching, "wrong lyrics", the song API and the .lrc download. HTTP is faked; no network."""
import json

from starlette.testclient import TestClient

from undertone import config, lyrics, storage
from undertone.web.app import create_app

BASE = "http://127.0.0.1:8888"
LRC = "[ti:Low Tide]\n[00:01.00]first line\n[00:05.50]second line\n[00:09.00]\n[00:12.25][00:30.00]chorus"


def owner(app):
    c = TestClient(app, base_url=BASE, client=("127.0.0.1", 1))
    c.get(f"/?token={app.state.security.launch_token}", follow_redirects=False)
    return c


def hd(c):
    return {"X-CSRF-Token": c.cookies.get("ml_csrf"), "Origin": BASE}


ROW = {"id": "t1", "name": "Low Tide", "album": "Shore", "artists": '["Nadia Calder"]', "duration_ms": 200_000}


def lrclib_rec(rid, **kw):
    return {"id": rid, "trackName": "Low Tide", "artistName": "Nadia Calder", "albumName": "Shore", "duration": 200.0,
            "instrumental": False, "plainLyrics": "first line\nsecond line", "syncedLyrics": LRC, **kw}


# ------------------------------------------------------------------ LRC helpers
def test_parse_lrc_handles_tags_offsets_multi_stamps_and_word_stamps():
    lines = lyrics.parse_lrc(LRC)
    assert [ln["t"] for ln in lines] == [1000, 5500, 9000, 12250, 30000]
    assert lines[-1]["text"] == "chorus" and lines[2]["text"] == ""
    assert lyrics.parse_lrc("[offset:500]\n[00:02.000]<00:02.10>hi <00:02.50>there")[0] == {"t": 1500, "text": "hi there"}
    assert lyrics.lrc_to_plain(LRC) == "first line\nsecond line\n\nchorus\nchorus"
    assert lyrics.is_lrc(LRC) and not lyrics.is_lrc("plain\ntext\nonly")
    assert lyrics.strip_credit_lines("[00:00.0]作词 : 某人\n[00:01.0]Composed by: X\n[00:02.0]real") == "[00:02.0]real"
    f = lyrics.lrc_file("Low Tide", ["Nadia Calder"], "Shore", 200_000, LRC, None)
    assert f.startswith("[ti:Low Tide]\n[ar:Nadia Calder]\n[al:Shore]\n[length:03:20]") and "[00:05.50]second line" in f
    assert lyrics.lrc_file("A]\nB", [], None, None, None, "x\ny").splitlines()[:1] == ["[ti:A B]"]


# ------------------------------------------------------------- source selection
def test_lrclib_synced_result_keeps_lrc_ref_and_credit(http):
    http.add("GET", "lrclib.net/api/get", lrclib_rec(42))
    tid, status, source, plain, synced, lrc, ref, url = lyrics.fetch_one(ROW)
    assert (status, source, synced, ref, url) == ("found", "lrclib", 1, "lrclib:42", "https://lrclib.net")
    assert lrc == LRC and plain.startswith("first line")


def test_wrong_record_is_skipped_for_the_next_match(http):
    http.add("GET", "lrclib.net/api/get", lrclib_rec(42))
    http.add("GET", "lrclib.net/api/search", [lrclib_rec(42), lrclib_rec(43, syncedLyrics=None, plainLyrics="other words")])
    res = lyrics.fetch_one(ROW, exclude={"lrclib:42"})
    assert res[1] == "found" and res[6] == "lrclib:43" and res[3] == "other words" and res[5] is None


def test_netease_is_opt_in_strict_and_cleaned(http):
    http.add("GET", "lrclib.net", (404, {}))
    http.add("GET", "api.lyrics.ovh", (404, {}))
    songs = {"result": {"songs": [
        {"id": 1, "name": "Low Tide", "artists": [{"name": "Nadia Calder"}], "duration": 260_000},   # wrong length
        {"id": 2, "name": "Low Tide (Live)", "artists": [{"name": "Nadia Calder"}], "duration": 200_500},  # live
        {"id": 3, "name": "Low Tide", "artists": [{"name": "Someone Else"}], "duration": 200_000},     # wrong artist
        {"id": 4, "name": "Low Tide", "artists": [{"name": "Nadia Calder"}], "duration": 200_900},
    ]}}
    http.add("GET", "music.163.com/api/search/get", songs)
    http.add("GET", "music.163.com/api/song/lyric?id=4",
             {"lrc": {"lyric": "[00:00.00] 作词 : 某人\n[00:01.00]first line\n[00:03.00]second line\n[00:05.00]third"}})
    assert lyrics.fetch_one(ROW)[1] == "not_found"
    assert not any("163.com" in c["url"] for c in http.calls)  # off unless opted in
    res = lyrics.fetch_one(ROW, use_netease=True)
    assert res[1:3] == ("found", "netease") and res[6] == "netease:4"
    assert res[7] == "https://music.163.com/#/song?id=4" and "作词" not in res[5] and res[3] == "first line\nsecond line\nthird"
    lyric_calls = [c["url"] for c in http.calls if "song/lyric" in c["url"]]
    assert lyric_calls and all("id=4" in u for u in lyric_calls)  # rejected candidates are never fetched
    assert lyrics.fetch_one(ROW, use_netease=True, exclude={"netease:4"})[1] == "not_found"


def test_netease_skips_instrumental_markers(http):
    http.add("GET", "lrclib.net", (404, {}))
    http.add("GET", "api.lyrics.ovh", (404, {}))
    http.add("GET", "music.163.com/api/search/get",
             {"result": {"songs": [{"id": 9, "name": "Low Tide", "artists": [{"name": "Nadia Calder"}], "duration": 200_000}]}})
    http.add("GET", "music.163.com/api/song/lyric", {"lrc": {"lyric": "[00:00.00]纯音乐，请欣赏"}})
    assert lyrics.fetch_one(ROW, use_netease=True)[1] == "not_found"


def test_whole_source_marked_wrong_is_skipped(http):
    http.add("GET", "lrclib.net", (404, {}))
    http.add("GET", "api.lyrics.ovh", {"lyrics": "ovh words"})
    assert lyrics.fetch_one(ROW)[2] == "lyrics.ovh"
    assert lyrics.fetch_one(ROW, exclude={"lyrics.ovh"})[1] == "not_found"


def test_run_passes_wrong_records_and_netease_setting(data_dir, monkeypatch):
    con = storage.connect()
    storage.upsert_source_track(con, "lastfm", "x", title="Low Tide", artists=["Nadia Calder"])
    tid = "lastfm:x"
    storage.save_lyrics(con, tid, "error", "boom", None, ref="lrclib:7")
    con.execute("UPDATE lyrics SET wrong=? WHERE track_id=?", (json.dumps(["lrclib:7"]), tid))
    con.commit()
    seen = {}

    def fake(row, use_yt=False, use_netease=False, exclude=()):
        seen.update(use_netease=use_netease, exclude=set(exclude))
        return row["id"], "found", "netease", "words", 1, LRC, "netease:5", "https://music.163.com/#/song?id=5"
    monkeypatch.setattr(lyrics, "fetch_one", fake)
    lyrics.run(con, lyrics.pending_rows(con), workers=1, use_netease=True)
    assert seen == {"use_netease": True, "exclude": {"lrclib:7"}}
    r = con.execute("SELECT * FROM lyrics WHERE track_id=?", (tid,)).fetchone()
    assert r["lrc"] == LRC and r["synced"] == 1 and r["ref"] == "netease:5" and json.loads(r["wrong"]) == ["lrclib:7"]


# ------------------------------------------------------------------- web API
def test_song_api_synced_lines_wrong_lyrics_paste_and_lrc_download(demo, http):
    con = storage.connect()
    tid = con.execute("SELECT id FROM tracks WHERE source='spotify' LIMIT 1").fetchone()["id"]
    storage.save_lyrics(con, tid, "found", "lrclib", "first line\nsecond line", 1, lrc=LRC, ref="lrclib:42",
                        url="https://lrclib.net")
    con.commit()
    app = create_app()
    c = owner(app)
    d = c.get(f"/api/tracks/{tid}").json()
    assert d["lyrics_lines"][1] == {"t": 5500, "text": "second line"} and d["lyrics_url"] == "https://lrclib.net"
    assert d["lyrics_source"] == "lrclib" and d["lyrics_wrong"] == 0

    f = c.get(f"/api/tracks/{tid}/lyrics.lrc")
    assert f.status_code == 200 and "[00:05.50]second line" in f.text
    assert "attachment" in f.headers["content-disposition"] and f.headers["content-disposition"].endswith(".lrc")

    # "wrong lyrics": the record is remembered and never reused; nothing else matches -> not found
    http.add("GET", "lrclib.net/api/get", lrclib_rec(42))
    http.add("GET", "lrclib.net/api/search", [lrclib_rec(42)])
    http.add("GET", "api.lyrics.ovh", (404, {}))
    r = c.post(f"/api/tracks/{tid}/lyrics", json={"action": "wrong"}, headers=hd(c)).json()
    assert r["lyrics_status"] == "not_found" and r["lyrics"] is None and r["lyrics_wrong"] == 1
    assert storage.wrong_lyrics(storage.connect(), tid) == ["lrclib:42"]
    # "Find lyrics again" keeps skipping it
    assert c.post(f"/api/tracks/{tid}/lyrics", json={"action": "refetch"}, headers=hd(c)).json()["lyrics_status"] == "not_found"
    assert c.get(f"/api/tracks/{tid}/lyrics.lrc").status_code == 404

    # pasting an LRC keeps its times
    r = c.post(f"/api/tracks/{tid}/lyrics", json={"text": LRC}, headers=hd(c)).json()
    assert r["lyrics_source"] == "manual" and len(r["lyrics_lines"]) == 5 and r["lyrics"].startswith("first line")
    r = c.post(f"/api/tracks/{tid}/lyrics", json={"text": "just\nplain"}, headers=hd(c)).json()
    assert r["lyrics_lines"] is None and r["lyrics"] == "just\nplain"


def test_netease_switch_is_owner_only_and_off_by_default(data_dir):
    assert config.DEFAULT_SETTINGS["lyrics"]["netease"] is False
    app = create_app()
    c = owner(app)
    r = c.put("/api/settings", json={"lyrics": {"netease": True}}, headers=hd(c)).json()
    assert r["settings"]["lyrics"]["netease"] is True
