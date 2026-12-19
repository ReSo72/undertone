"""Capture UI screenshots with Playwright against a running undertone (use the demo data!).

    python scripts/make_demo_data.py demo-data --multi --covers --lrc
    UNDERTONE_DATA=demo-data UNDERTONE_LAUNCH_TOKEN=shots undertone web --no-browser --port 8899
    UNDERTONE_LAUNCH_TOKEN=shots python scripts/screenshots.py http://127.0.0.1:8899 docs/screenshots [--quick]

--readme captures only the README set (fixed names in docs/screenshots), with the local AI detection
results mocked, and saves every PNG without metadata chunks.
"""
from __future__ import annotations

import json
import os
import struct
import sys
import zlib
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8899"
OUT = Path(sys.argv[2] if len(sys.argv) > 2 else "docs/screenshots")
QUICK = "--quick" in sys.argv
README = "--readme" in sys.argv
OUT.mkdir(parents=True, exist_ok=True)

SIZES = {"desktop": (1440, 900), "mobile": (390, 844)}
if not QUICK:
    SIZES.update({"m360": (360, 780), "m412": (412, 915)})


def settle(page, ms=500):
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(ms)


KEEP_CHUNKS = {b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS"}


def strip_png(path: Path):
    """Drop every ancillary PNG chunk (tEXt, iTXt, zTXt, eXIf, tIME, ...) and recompress IDAT at level 9."""
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n", path
    chunks, idat, i = [], b"", 8
    while i < len(data):
        n = struct.unpack(">I", data[i:i + 4])[0]
        kind, body = data[i + 4:i + 8], data[i + 8:i + 8 + n]
        i += 12 + n
        if kind == b"IDAT":
            idat += body
        elif kind in KEEP_CHUNKS:
            chunks.append((kind, body))
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)
    out = b"\x89PNG\r\n\x1a\n"
    for kind, body in chunks:
        if kind == b"IEND":
            out += chunk(b"IDAT", zlib.compress(zlib.decompress(idat), 9))
        out += chunk(kind, body)
    path.write_bytes(out)


# Local AI tools as a typical machine might report them (the README never shows the real machine).
MOCK_DETECT = {"hosted": False, "results": {
    "claude_code": {"id": "claude_code", "state": "detected", "fix": None, "installed": True, "signed_in": True,
                    "version": "2.1.40 (Claude Code)", "auth_method": "claude.ai"},
    "ollama": {"id": "ollama", "state": "detected", "fix": None, "installed": True, "version": "0.13.2",
               "models": ["qwen3:8b", "gemma3:12b", "llama3.2:3b"], "base_url": "http://127.0.0.1:11434",
               "suggested_model": "qwen3:8b"},
    "lmstudio": {"id": "lmstudio", "state": "not_running", "fix": "start_lmstudio", "installed": True, "models": [],
                 "loaded": [], "base_url": "http://127.0.0.1:1234/v1", "suggested_model": "qwen3-8b"},
}}


def readme_set():
    """The screenshots the README uses: fixed names, dark/light, English/Arabic, desktop and phone."""
    problems, saved = [], []
    token = os.environ.get("UNDERTONE_LAUNCH_TOKEN", "")
    with sync_playwright() as p:
        browser = p.chromium.launch()

        def open_ctx(theme, lang, w, h, scale=None):
            mobile = w < 600
            ctx = browser.new_context(viewport={"width": w, "height": h}, device_scale_factor=scale or (2 if mobile else 1),
                                      is_mobile=mobile, has_touch=mobile, color_scheme=theme)
            page = ctx.new_page()
            tag = f"{theme}/{lang}/{w}"
            page.on("console", lambda m: m.type == "error" and problems.append(f"{tag} console: {m.text}"))
            page.on("pageerror", lambda e: problems.append(f"{tag} pageerror: {e}"))
            page.route("**/api/providers-detect*", lambda r: r.fulfill(status=200, content_type="application/json",
                                                                        body=json.dumps(MOCK_DETECT)))
            page.goto(f"{BASE}/?token={token}")
            page.evaluate("([t,l]) => { localStorage.setItem('ml-theme', t); localStorage.setItem('ml-theme-set','1');"
                          " localStorage.setItem('ml-lang', l); localStorage.setItem('ml-lang-set','1'); sessionStorage.clear(); }",
                          [theme, lang])
            return ctx, page

        def go(page, route, prep=None):
            page.goto(f"{BASE}/#/{route}")
            page.reload()
            settle(page, 800)
            if prep:
                prep()
                settle(page, 900)
            page.evaluate("document.querySelectorAll('.toast, .toasts > *').forEach((t) => t.remove())")

        def save(page, name, locator=None, pad=0):
            path = OUT / f"{name}.png"
            if locator is None:
                page.screenshot(path=str(path))
            else:
                el = page.locator(locator).first
                el.scroll_into_view_if_needed()
                page.wait_for_timeout(300)
                if pad:
                    b = el.bounding_box()
                    page.screenshot(path=str(path), clip={"x": max(0, b["x"] - pad), "y": max(0, b["y"] - pad),
                                                          "width": b["width"] + 2 * pad, "height": b["height"] + 2 * pad})
                else:
                    el.screenshot(path=str(path))
            strip_png(path)
            saved.append(path)

        def prompt(page, lang):
            page.fill("#prompt", "أغاني عربية وإنجليزية عن الحنين للبيت، 16 أغنية" if lang == "ar"
                      else "Arabic and English songs about missing home, 16 songs")
            page.wait_for_timeout(1200)

        def first_song(page, arabic=False):
            js = ("[...document.querySelectorAll('.lib-title')].find(a => /[\u0600-\u06ff]/.test(a.textContent))?.getAttribute('href')"
                  if arabic else "document.querySelector('.lib-title')?.getAttribute('href')")
            go(page, "library")
            return page.evaluate(js).lstrip("#/")

        # desktop, dark, English
        ctx, page = open_ctx("dark", "en", 1440, 900)
        go(page, "build", lambda: prompt(page, "en"))
        save(page, "build-desktop-dark-en")
        go(page, "library")
        save(page, "library-desktop-dark-en")
        go(page, first_song(page))
        save(page, "song-desktop-dark-en")
        go(page, "playlists")
        save(page, "playlists-desktop-dark-en")
        go(page, "settings")
        save(page, "settings-desktop-dark-en")
        ctx.close()

        # settings panels, cropped (taller viewport, sharper)
        ctx, page = open_ctx("dark", "en", 1100, 1600, scale=2)
        go(page, "settings", lambda: page.evaluate(
            "document.querySelectorAll('#s-sources details.source-card').forEach((d) => d.open = /YouTube/.test(d.querySelector('summary').textContent))"))
        save(page, "sources-desktop-dark-en", "#s-sources")
        go(page, "settings")
        page.wait_for_selector(".local-setup .pill-ok")
        save(page, "local-setup-desktop-dark-en", ".local-setup-wrap", pad=16)
        save(page, "about-desktop-dark-en", "#s-about")
        ctx.close()

        # desktop, light, Arabic
        ctx, page = open_ctx("light", "ar", 1440, 900)
        go(page, first_song(page, arabic=True))
        save(page, "song-arabic-desktop-light-ar")
        ctx.close()

        # phone
        ctx, page = open_ctx("dark", "en", 390, 844)
        go(page, "library")
        save(page, "library-mobile-dark-en")
        go(page, "status")
        save(page, "status-mobile-dark-en")
        go(page, "build", lambda: (prompt(page, "en"), page.locator(".sheet-foot").scroll_into_view_if_needed()))
        save(page, "build-foot-mobile-dark-en")
        go(page, "library", lambda: (page.fill("#lib-q", "zz no such song"), page.wait_for_timeout(900)))
        save(page, "library-empty-mobile-dark-en")
        ctx.close()

        ctx, page = open_ctx("light", "ar", 390, 844)
        go(page, "build", lambda: prompt(page, "ar"))
        save(page, "build-mobile-light-ar")
        go(page, "build", lambda: (prompt(page, "ar"), page.select_option("#pl-dest", "youtube"),
                                   page.locator(".sheet-foot").scroll_into_view_if_needed()))
        save(page, "build-dest-mobile-light-ar")
        ctx.close()
        browser.close()
    for path in saved:
        print(f"{path.name:40} {path.stat().st_size // 1024:5} KB")
    print(f"{len(problems)} problems")
    for pr in problems[:40]:
        print(" -", pr)


def main():
    if README:
        return readme_set()
    problems = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for theme in ("dark", "light"):
            for lang in ("en", "ar"):
                if QUICK and (theme, lang) not in (("dark", "en"), ("light", "ar")):
                    continue
                for size_name, (w, h) in SIZES.items():
                    if size_name in ("m360", "m412") and (theme, lang) != ("dark", "en"):
                        continue
                    mobile = w < 600
                    ctx = browser.new_context(viewport={"width": w, "height": h}, device_scale_factor=2 if mobile else 1,
                                              is_mobile=mobile, has_touch=mobile, color_scheme=theme)
                    page = ctx.new_page()
                    page.on("console", lambda m, tag=f"{theme}/{lang}/{size_name}": m.type in ("error", "warning") and problems.append(f"{tag} console {m.type}: {m.text}"))
                    page.on("pageerror", lambda e, tag=f"{theme}/{lang}/{size_name}": problems.append(f"{tag} pageerror: {e}"))
                    page.goto(BASE + "/?token=" + os.environ.get("UNDERTONE_LAUNCH_TOKEN", ""))  # launch link
                    page.evaluate("([t,l]) => { localStorage.setItem('ml-theme', t); localStorage.setItem('ml-theme-set','1'); localStorage.setItem('ml-lang', l); localStorage.setItem('ml-lang-set','1'); sessionStorage.clear(); }", [theme, lang])
                    tag = f"{size_name}-{theme}-{lang}"

                    def shot(route, name, prep=None, full=False):
                        page.goto(f"{BASE}/#/{route}")
                        page.reload()
                        settle(page)
                        if prep:
                            prep()
                            settle(page, 700)
                        path = OUT / f"{name}-{tag}.png"
                        page.screenshot(path=str(path), full_page=full and not mobile)
                        overflow = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
                        if overflow > 1:
                            problems.append(f"{tag} {name}: horizontal overflow {overflow}px")

                    def fill_prompt():
                        prompt = "أغاني حزينة وعربية وإنجليزية عن الحنين، 16 أغنية" if lang == "ar" else "Arabic and English songs about missing home, 16 songs"
                        page.fill("#prompt", prompt)
                        page.wait_for_timeout(900)

                    shot("build", "build", fill_prompt)

                    def to_foot():
                        fill_prompt()
                        page.locator(".sheet-foot").scroll_into_view_if_needed()
                    shot("build", "build-foot", to_foot)
                    if not QUICK or size_name == "desktop":
                        shot("library", "library")
                        first = page.evaluate("document.querySelector('.lib-title')?.getAttribute('href')")
                        ar_song = page.evaluate("[...document.querySelectorAll('.lib-title')].find(a => /[\u0600-\u06ff]/.test(a.textContent))?.getAttribute('href')")
                        if first:
                            shot(first.lstrip("#/"), "song")
                        if ar_song:
                            shot(ar_song.lstrip("#/"), "song-arabic")
                        if mobile:
                            shot("library", "library-filters", lambda: page.click(".filters-toggle"))
                        shot("status", "status", full=True)
                        shot("playlists", "playlists")
                        shot("settings", "settings")
                        shot("welcome/spotify", "welcome")
                    missing = page.evaluate("[...(window.__missingI18n || [])]")
                    if missing:
                        problems.append(f"{tag} missing i18n: {missing}")
                    ctx.close()
        browser.close()
    (OUT / "_problems.json").write_text(json.dumps(problems, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"{len(problems)} problems")
    for pr in problems[:40]:
        print(" -", pr)


if __name__ == "__main__":
    main()
