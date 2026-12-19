"""Song list files (import under the local source, transfer CSV export), the local folder check, and
databases that still hold songs of platforms Undertone no longer supports. Made-up songs; no network."""
import json
import urllib.parse

import pytest
from starlette.testclient import TestClient

from undertone import sources, storage
from undertone.sources import transfer
from undertone.sources.base import SourceError
from undertone.web.app import create_app

BASE = "http://127.0.0.1:8888"


def owner(app):
    c = TestClient(app, base_url=BASE, client=("127.0.0.1", 1))
    c.get(f"/?token={app.state.security.launch_token}", follow_redirects=False)
    return c


def hd(c):
    return {"X-CSRF-Token": c.cookies.get("ml_csrf"), "Origin": BASE}


# ==================================================================== transfer
TMM = ("Track name,Artist name,Album,Playlist name,Type,ISRC\n"
       "Low Tide,Nadia Calder,Shore,Mix,Playlist,USAAA0000001\n"
       "\"Wait for the Ferry\",\"The Paper Lanterns\",,Mix,Playlist,\n"
       ",Nobody,,Mix,Playlist,\n")


def test_parse_transfer_files():
    rows = transfer.parse_list("\ufeff" + TMM)
    assert len(rows) == 2 and rows[0]["isrc"] == "USAAA0000001" and rows[0]["artists"] == ["Nadia Calder"]
    exportify = "Track Name;Artist Name(s);Duration (ms);ISRC\nOpen Road;Kite Theory;201000;GB-BBB-00-00002\n"
    r = transfer.parse_list(exportify)[0]
    assert r["duration_ms"] == 201000 and r["isrc"] == "GBBBB0000002"
    tsv = "title\tartist\tlength\nGrey Morning\tJune Harrow\t3:05\n"
    assert transfer.parse_list(tsv)[0]["duration_ms"] == 185_000
    plain = transfer.parse_list("1. ليال - رسالة من بعيد\nNadia Calder – Low Tide\nnot a song line\n")
    assert [(x["artists"], x["title"]) for x in plain] == [(["ليال"], "رسالة من بعيد"), (["Nadia Calder"], "Low Tide")]
    with pytest.raises(SourceError):
        transfer.parse_list("only,headers\n")
    with pytest.raises(SourceError):
        transfer.parse_list("x" * (5 * 1024 * 1024))


def test_transfer_csv_export_is_formula_safe(data_dir):
    out = transfer.export_transfer_csv([{"title": "=cmd()", "artists": ["@evil", "B"], "album": "", "isrc": "X"}], "Mine")
    lines = out.splitlines()
    assert lines[0] == "Track name,Artist name,Album,Playlist name,Type,ISRC"
    assert lines[1] == "'=cmd(),\"'@evil, B\",,Mine,Playlist,X"


def test_file_import_and_transfer_export_api(demo, tmp_path):
    app = create_app()
    c = owner(app)
    r = c.post("/api/sources/local/import", json={"text": TMM}, headers=hd(c))
    assert r.status_code == 200 and r.json()["imported"] == 2
    loc = next(s for s in r.json()["sources"] if s["id"] == "local")
    assert loc["file_import"] and loc["imported"] == 2 and loc["songs"] == 2
    # importing again doesn't duplicate
    assert c.post("/api/sources/local/import", json={"text": TMM}, headers=hd(c)).json()["new"] == 0
    assert c.post("/api/sources/lastfm/import", json={"text": TMM}, headers=hd(c)).status_code == 400
    assert c.post("/api/sources/local/import", json={"text": "nothing useful"}, headers=hd(c)).status_code == 400
    # a folder scan keeps the imported songs (they aren't files in the folder)
    music = tmp_path / "Music"
    music.mkdir()
    (music / "Kite Theory - Open Road.mp3").write_bytes(b"x")
    sources.save_settings_for("local", {"folder": str(music)})
    con = storage.connect()
    res = sources.get("local").sync(con)
    assert res["unliked"] == 0 and res["source_songs"] == 1
    ids = [x["id"] for x in con.execute("SELECT id FROM tracks WHERE source='local' AND liked=1 AND source_id LIKE 'f-%'")]
    assert len(ids) == 2
    e = c.post("/api/playlists/export", json={"format": "transfer", "name": "Road", "track_ids": ids}, headers=hd(c))
    assert e.status_code == 200 and e.text.startswith("Track name,Artist name")
    assert "Road%20%28transfer%29.csv" in e.headers["content-disposition"]
    m = c.post("/api/playlists/match", json={"destination": "transfer", "track_ids": ids}, headers=hd(c)).json()
    assert len(m["matched"]) == 2 and not m["unmatched"]


# ============================================================ removed platforms
def test_songs_and_links_of_a_removed_platform_are_harmless(demo):
    """A database from a build that had platforms since removed: their songs, cached matches and settings
    must not break listing, matching, exports, covers or syncing."""
    from undertone import art, catalog
    con = storage.connect()
    gone = "oldsource"
    tid = storage.upsert_source_track(con, gone, "123", title="Low Tide", artists=["Nadia Calder"], album="Shore",
                                      duration_ms=200000, isrc="USAAA0000009", url="https://example.com/track/123")
    spot = con.execute("SELECT id FROM tracks WHERE source='spotify' LIMIT 1").fetchone()["id"]
    con.execute("INSERT OR REPLACE INTO source_links(track_id, destination, target_id, method, matched_at) "
                "VALUES(?,?,?,?,?)", (spot, gone, "999", "search", 1.0))
    con.commit()
    sources.save_settings_for(gone, {"enabled": True, "user_id": "123"})
    assert gone not in sources.CLASSES and gone not in sources.SPECS
    assert storage.counts_by_source(con)[gone] == 1
    assert catalog.detail(con, tid)["title"] == "Low Tide"
    assert any(e["id"] == tid for e in sources.entries(con, [tid, spot]))
    assert sources.resolve(con, [tid, spot], "csv", search=False)["destination"] == "csv"
    with pytest.raises(SourceError):
        sources.get(gone)
    rep = art.backfill(con)  # covers: the removed platform is skipped, not an error
    assert rep["sources"][gone]["skipped"]
    app = create_app()
    c = owner(app)
    data = c.get("/api/sources").json()
    assert gone not in {s["id"] for s in data["sources"]} and gone not in data["destinations"]
    assert c.get("/api/library").status_code == 200
    assert c.put(f"/api/sources/{gone}", json={"enabled": True}, headers=hd(c)).status_code == 404
    assert c.post(f"/api/sources/{gone}/import", json={"text": TMM}, headers=hd(c)).status_code == 404
    assert c.post("/api/playlists", json={"name": "x", "track_ids": [spot], "destination": gone},
                  headers=hd(c)).status_code == 400
    ex = c.post("/api/playlists/export", json={"format": "transfer", "name": "Mix", "track_ids": [tid, spot]}, headers=hd(c))
    assert ex.status_code == 200 and "Low Tide" in ex.text
    m = c.post("/api/playlists/match", json={"destination": "transfer", "track_ids": [tid, spot]}, headers=hd(c))
    assert m.status_code == 200 and len(m.json()["matched"]) == 2


# ==================================================================== local folder
def test_local_folder_check_and_sidecar_lrc(data_dir, tmp_path):
    music = tmp_path / "Music"
    (music / "a").mkdir(parents=True)
    (music / "a" / "Nadia Calder - Low Tide.flac").write_bytes(b"not really audio")
    (music / "a" / "Nadia Calder - Low Tide.lrc").write_text("[00:01.00]one\n[00:02.00]two\n[00:03.00]three", encoding="utf-8")
    (music / "Kite Theory - Open Road.mp3").write_bytes(b"x")
    (music / "song.ape").write_bytes(b"x")
    app = create_app()
    c = owner(app)
    r = c.post("/api/local/check", json={"folder": str(music)}, headers=hd(c)).json()
    assert r["supported"] == 2 and r["by_type"] == {".flac": 1, ".mp3": 1} and r["lrc"] == 1
    assert r["unsupported"] == 1 and r["unsupported_types"] == [".ape"] and r["readable"]
    for folder, code in (("relative/path", "not_absolute"), (str(tmp_path / "nope"), "missing"),
                         (str(music / "song.ape"), "not_dir"), ("", "empty")):
        bad = c.post("/api/local/check", json={"folder": folder}, headers=hd(c))
        assert bad.status_code == 400 and bad.json()["code"] == code, folder
    assert "suggestions" in c.get("/api/local/suggest").json()
    sources.save_settings_for("local", {"folder": str(music)})
    con = storage.connect()
    res = sources.get("local").sync(con)
    assert res["lyrics_from_tags"] == 1
    row = con.execute("SELECT l.* FROM lyrics l JOIN tracks t ON t.id=l.track_id WHERE t.name='Low Tide'").fetchone()
    assert row["source"] == "local-lrc" and row["lrc"].startswith("[00:01.00]one") and row["plain"] == "one\ntwo\nthree"
