"""Capture UI screenshots with Playwright against a running undertone (use the demo data!).

    UNDERTONE_DATA=demo-data UNDERTONE_LAUNCH_TOKEN=shots undertone web --no-browser --port 8899
    UNDERTONE_LAUNCH_TOKEN=shots python scripts/screenshots.py http://127.0.0.1:8899 docs/screenshots [--quick]
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8899"
OUT = Path(sys.argv[2] if len(sys.argv) > 2 else "docs/screenshots")
QUICK = "--quick" in sys.argv
OUT.mkdir(parents=True, exist_ok=True)

SIZES = {"desktop": (1440, 900), "mobile": (390, 844)}
if not QUICK:
    SIZES.update({"m360": (360, 780), "m412": (412, 915)})


def settle(page, ms=500):
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(ms)


def main():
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
