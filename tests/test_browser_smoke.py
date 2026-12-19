"""Headless browser smoke test (skipped when Playwright or its Chromium isn't installed)."""
import socket
import threading
import time

import pytest

playwright = pytest.importorskip("playwright.sync_api")


@pytest.fixture
def server(demo):
    import uvicorn

    from undertone.web.app import create_app
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    app = create_app(port=port, launch_token="smoke-test-token")
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    srv.should_exit = True
    t.join(5)


def test_ui_smoke(server):
    errors = []
    with playwright.sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except Exception as e:  # browsers not installed
            pytest.skip(f"chromium unavailable: {e}")
        page = browser.new_page(viewport={"width": 1280, "height": 860})
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: m.type == "error" and errors.append(m.text))
        page.goto(server + "/?token=smoke-test-token")  # launch link -> session cookie -> redirect to /
        page.goto(server + "/#/build")
        page.wait_for_selector("#prompt")
        page.fill("#prompt", "arabic and english songs about missing home, 8 songs")
        page.wait_for_selector(".srow:nth-child(8)")
        assert page.locator(".srow").count() == 8
        assert page.input_value("#size") == "8"
        assert page.input_value(".sheet-name") == "Missing home"
        # keyboard reorder announces and moves
        first = page.locator(".srow").first.get_attribute("data-id")
        page.locator(".srow-handle").first.focus()
        page.keyboard.press("ArrowDown")
        assert page.locator(".srow").nth(1).get_attribute("data-id") == first
        assert page.evaluate("document.activeElement.classList.contains('srow-handle')")
        # remove + add back from candidates
        page.locator(".srow-x").first.click()
        assert page.locator(".srow").count() == 7
        page.locator("#tab-cands").evaluate("el => el.click()")
        page.locator(".cand .icon-btn").first.click()
        assert page.locator(".srow").count() == 8
        # nothing connected: the default is a CSV download; Spotify needs a sign-in first
        assert page.input_value("#pl-dest") == "csv" and not page.locator(".btn-create").is_disabled()
        page.select_option("#pl-dest", "spotify")
        assert page.locator(".btn-create").is_disabled()
        assert "Spotify" in page.locator(".create-hint").inner_text()
        # library filters
        page.goto(server + "/#/library")
        page.wait_for_selector(".lib-row:not(.lib-head)")
        page.fill("#lib-q", "zzzz-no-match")
        page.wait_for_selector(".empty-title")
        # Arabic switches the document to RTL
        page.goto(server + "/#/settings")
        page.check("#lang-ar")
        page.wait_for_selector("html[dir=rtl]", state="attached")
        page.wait_for_selector("h1:has-text('الإعدادات')")
        # song page with synced lyrics, in Arabic (RTL), plus the local setup panel strings
        from undertone import storage
        con = storage.connect()
        tid = con.execute("SELECT track_id FROM lyrics WHERE status='found' LIMIT 1").fetchone()[0]
        storage.save_lyrics(con, tid, "found", "lrclib", "a\nb\nc", 1, lrc="[00:01.00]a\n[00:02.00]b\n[00:03.00]c")
        con.commit()
        page.goto(f"{server}/#/song/{tid}")
        page.wait_for_selector(".lyrics-synced .lyric-line:nth-child(3)")
        page.check("#lyr-view-plain")
        page.wait_for_selector(".song-lyrics .lyrics")
        # phone width: no horizontal overflow on the main screens
        page.set_viewport_size({"width": 360, "height": 780})
        for route in ("build", "library", "status", "settings", "playlists"):
            page.goto(f"{server}/#/{route}")
            page.wait_for_load_state("networkidle")
            overflow = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
            assert overflow <= 1, f"{route} overflows by {overflow}px"
        missing = page.evaluate("[...(window.__missingI18n || [])]")
        browser.close()
    assert not missing, missing
    assert not errors, errors


# Samples the page on every animation frame from the very first one, so a test can see what a reload
# actually paints before the app has its data.
FRAME_SAMPLER = """
window.__frames = [];
(function sample() {
  const root = document.documentElement, body = document.body;
  if (body) {
    const rail = document.querySelector('.rail');
    const main = document.getElementById('main');
    const ready = body.classList.contains('ready');
    window.__frames.push({
      theme: root.dataset.theme, dir: root.dir, lang: root.lang,
      rail: !!rail && getComputedStyle(rail).display !== 'none',
      navItems: document.querySelectorAll('#rail-nav .nav-item').length,
      ready, h1: ready && main ? (main.querySelector('h1') || {}).textContent || '' : null,
    });
  }
  if (window.__frames.length < 600) requestAnimationFrame(sample);
})();
"""


def test_reload_paints_the_right_screen_first(server):
    """No wrong theme, direction, layout or screen is ever painted while a reload boots."""
    with playwright.sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except Exception as e:  # browsers not installed
            pytest.skip(f"chromium unavailable: {e}")
        ctx = browser.new_context(viewport={"width": 1280, "height": 800}, color_scheme="dark")
        page = ctx.new_page()
        page.goto(server + "/?token=smoke-test-token")
        page.wait_for_selector("body.ready")
        page.evaluate("""() => { localStorage.setItem('ml-theme', 'light'); localStorage.setItem('ml-theme-set', '1');
                                 localStorage.setItem('ml-lang', 'ar'); localStorage.setItem('ml-lang-set', '1'); }""")
        ctx.add_init_script(FRAME_SAMPLER)
        # slow the API down so the boot wait is real
        page.route("**/api/**", lambda route: (time.sleep(0.15), route.continue_()))

        page.goto(server + "/#/library")
        page.reload()
        page.wait_for_selector("body.ready")
        page.wait_for_timeout(200)
        frames = page.evaluate("window.__frames")
        assert frames, "no frames sampled"
        for f in frames:
            assert (f["theme"], f["dir"], f["lang"]) == ("light", "rtl", "ar"), f
            assert f["rail"] and f["navItems"] == 5, f
        shown = [f["h1"] for f in frames if f["h1"] is not None]
        assert shown and all(h == "المكتبة" for h in shown), set(shown)

        # the wizard never flashes the navigation rail
        page.goto(server + "/#/welcome/intro")
        page.reload()
        page.wait_for_selector("body.ready")
        frames = page.evaluate("window.__frames")
        assert frames and not any(f["rail"] for f in frames), [f for f in frames if f["rail"]][:1]
        browser.close()
