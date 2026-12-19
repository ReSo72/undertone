"""Fixes from the pre-release review: service worker shell, cover downloads, song list files, error strings."""
import json
import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "src" / "undertone" / "web" / "static"


# ================================================================ service worker
def _shell() -> list[str]:
    src = (STATIC / "sw.js").read_text(encoding="utf-8")
    block = re.search(r"const SHELL = \[(.*?)\];", src, re.S).group(1)
    return re.findall(r'"([^"]+)"', block)


def test_sw_shell_has_no_duplicates_and_every_file_exists():
    shell = _shell()
    assert len(shell) == len(set(shell)), "cache.addAll() rejects duplicate requests"
    for path in shell:
        if path in ("/", "/manifest.webmanifest"):
            continue
        assert path.startswith("/static/") and (STATIC / path[len("/static/"):]).is_file(), path
    # every module the app loads is cached for offline use (the Apple popup window is separate)
    for f in (STATIC / "js").rglob("*.js"):
        rel = "/static/" + f.relative_to(STATIC).as_posix()
        if f.name != "apple-connect.js":
            assert rel in shell, rel


# ================================================================ cover downloads
import os  # noqa: E402
import time  # noqa: E402

import pytest  # noqa: E402

from undertone import art, storage  # noqa: E402
from undertone.net import Response  # noqa: E402

from tests.test_covers import JPEG, client, fake, sp_track  # noqa: E402,F401


def test_art_endpoint_does_not_wait_for_a_download_slot(client, monkeypatch):
    con = storage.connect()
    storage.upsert_track(con, sp_track(7))
    con.commit()
    tid = f"{7:022d}"
    calls = fake(monkeypatch, lambda u: Response(200, {}, JPEG))
    taken = [art._fetch_slots.acquire(blocking=False) for _ in range(4)]  # four slow downloads in progress
    try:
        assert all(taken)
        t0 = time.monotonic()
        r = client.get(f"/api/art/{tid}?s=300")
        assert time.monotonic() - t0 < 2
        assert r.status_code == 503 and r.json()["code"] == "busy" and r.headers["retry-after"]
        assert "no-store" in r.headers["cache-control"] and not calls
        assert not list(art.cache_dir().glob("*.miss")) if art.cache_dir().is_dir() else True
        with pytest.raises(art.Busy):
            art.cached("https://i.scdn.co/image/mid7", wait=False)
    finally:
        for ok in taken:
            if ok:
                art._fetch_slots.release()
    assert client.get(f"/api/art/{tid}?s=300").status_code == 200  # a slot is free again
    # a cached image is served even while every slot is taken
    taken = [art._fetch_slots.acquire(blocking=False) for _ in range(4)]
    try:
        assert client.get(f"/api/art/{tid}?s=300").status_code == 200
    finally:
        for ok in taken:
            if ok:
                art._fetch_slots.release()


def _age_miss(url: str, seconds: int):
    m = art.cache_dir() / f"{art._key(url)}.miss"
    t = time.time() - seconds
    os.utime(m, (t, t))


@pytest.mark.parametrize("resp,permanent", [
    (Response(404, {}, b""), True), (Response(403, {}, b""), True),
    (Response(200, {}, b"<html>not an image</html>"), True), (Response(0, {}, b"response too large"), True),
    (Response(0, {}, b"timed out"), False), (Response(429, {}, b""), False), (Response(503, {}, b""), False),
])
def test_only_permanent_cover_failures_are_remembered_for_a_day(data_dir, monkeypatch, resp, permanent):
    url = "https://i.scdn.co/image/x"
    calls = fake(monkeypatch, lambda u: resp)
    assert art.cached(url) is None
    assert art.cached(url) is None
    assert len(calls) == 1  # never hammered right away
    _age_miss(url, art.RETRY_TTL + 5)
    assert art.cached(url) is None
    assert len(calls) == (1 if permanent else 2)
    _age_miss(url, art.MISS_TTL + 5)
    assert art.cached(url) is None
    assert len(calls) == (2 if permanent else 3)


def test_disallowed_cover_url_is_never_fetched(data_dir, monkeypatch):
    calls = fake(monkeypatch, lambda u: Response(200, {}, JPEG))
    assert art.cached("https://evil.example/x.jpg") is None and not calls


# ================================================================ song list files
from undertone import sources  # noqa: E402
from undertone.sources import transfer  # noqa: E402
from undertone.sources.base import SourceError  # noqa: E402
from undertone.web.app import create_app  # noqa: E402

from tests.test_new_sources import TMM, hd, owner  # noqa: E402


def test_oversized_csv_field_is_a_clean_400(demo):
    huge = "Track name,Artist name\n\"" + "x" * 200_000 + "\",Someone\n"
    with pytest.raises(SourceError) as e:
        transfer.parse_list(huge)
    assert e.value.code == "bad_value"
    c = owner(create_app())
    r = c.post("/api/sources/local/import", json={"text": huge}, headers=hd(c))
    assert r.status_code == 400 and r.json()["code"] == "bad_value"


def test_reimport_replaces_the_previous_import(demo):
    con = storage.connect()
    first = transfer.import_rows(con, "local", transfer.parse_list("Nadia Calder - Low Tide\nKite Theory - Open Road\n"))
    assert first == {"imported": 2, "new": 2, "removed": 0}
    second = transfer.import_rows(con, "local", transfer.parse_list("Kite Theory - Open Road\nJune Harrow - Grey Morning\n"))
    assert second == {"imported": 2, "new": 1, "removed": 1}
    liked = {r["name"] for r in con.execute("SELECT name FROM tracks WHERE source='local' AND liked=1")}
    assert liked == {"Open Road", "Grey Morning"}
    # songs of other platforms are untouched
    assert con.execute("SELECT COUNT(*) FROM tracks WHERE source='spotify' AND liked=1").fetchone()[0] > 0


def test_song_list_import_renders_and_works_under_local_files(demo, tmp_path):
    playwright = pytest.importorskip("playwright.sync_api")
    import socket
    import threading
    import uvicorn
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    app = create_app(port=port, launch_token="import-test-token")
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.05)
    base = f"http://127.0.0.1:{port}"
    f = tmp_path / "songs.csv"
    f.write_text(TMM, encoding="utf-8")
    errors = []
    try:
        with playwright.sync_playwright() as p:
            try:
                browser = p.chromium.launch()
            except Exception as e:
                pytest.skip(f"chromium unavailable: {e}")
            page = browser.new_page()
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base + "/?token=import-test-token")
            page.goto(base + "/#/settings")
            page.wait_for_selector("#imp-local", state="attached")
            card = page.locator("details.source-card", has=page.locator("#imp-local"))
            assert "Local files" in card.locator(".source-name").inner_text()
            card.locator("summary").click()
            assert "another music service" in card.locator(".import-box").inner_text()
            page.set_input_files("#imp-local", str(f))
            card.locator(".import-box button").click()
            # the toast (the card re-renders with the new song count, so its status line is replaced)
            page.wait_for_selector("text=Imported 2 songs", state="attached")
            missing = page.evaluate("[...(window.__missingI18n || [])]")
            browser.close()
    finally:
        srv.should_exit = True
        th.join(5)
    assert not missing and not errors, (missing, errors)
    con = storage.connect()
    assert con.execute("SELECT COUNT(*) FROM tracks WHERE source='local' AND liked=1 AND source_id LIKE 'f-%'").fetchone()[0] == 2
    assert sources.settings_for("local")["imported"] == 2


# ================================================================ error strings
def _keys(*names) -> set[str]:
    keys = set()
    for n in names:
        keys |= set(re.findall(r'"([\w.-]+)":', (STATIC / "js" / n).read_text(encoding="utf-8")))
    return keys


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_server_error_codes_have_strings(lang):
    keys = _keys(f"i18n-{lang}.js", f"i18n-extra-{lang}.js")
    for code in ("covers_off", "lyrics_hidden", "not_dir", "missing", "not_absolute", "system", "bad_value"):
        assert f"error.code.{code}" in keys, (lang, code)
