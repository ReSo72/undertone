"""Undertone command line.

Commands (run ``undertone <cmd> -h`` for options):
  web               start the web app (127.0.0.1 by default; --lan for your phone)
  setup             save your Spotify app Client ID
  auth              sign in to Spotify (PKCE, opens browser)
  logout            forget the Spotify sign-in
  sync              pull Liked Songs into the local cache (incremental)
  lyrics            fetch lyrics for songs that don't have them yet (cached)
  status            show cache statistics
  analyze           analyse pending songs with the configured AI provider
  estimate          token/cost estimate for analysing every pending song
  providers         list AI providers; --use ID [--model M] to switch
  set-key           store an API key for a provider (prompted, never echoed)
  export-pending    write batches of songs needing analysis (Claude Code subagents)
  import-analysis   store analysis JSON produced by Claude Code subagents
  catalog           print compact analysed catalog (filterable) for selection
  show              print details (and optionally lyrics) of specific tracks
  build             build a playlist locally from a plain-language request
  create-playlist   create a Spotify playlist from a list of track IDs
  missing           list songs whose lyrics weren't found
  set-lyrics        manually store lyrics for a track
  delete-data       delete all Spotify-derived data and the sign-in
"""
from __future__ import annotations

import argparse
import getpass
import http.server
import json
import sys
import threading
import webbrowser
from pathlib import Path

from undertone import (__version__, analysis, builder, catalog, config, keystore, lyrics, providers, spotify,
                      storage)

for _s in (sys.stdout, sys.stderr):  # Windows consoles default to cp1252; Arabic would crash print()
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


_CTRL = None


def safe(text) -> str:
    """Strip terminal control characters (ANSI escapes etc.) from data before printing it:
    song titles and lyrics come from outside and must not be able to drive the terminal."""
    global _CTRL
    if _CTRL is None:
        import re
        _CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]")
    return _CTRL.sub("", str(text))


def die(msg: str, code: int = 1):
    print(f"error: {msg}", file=sys.stderr)
    sys.exit(code)


def out_json(obj):
    print(safe(json.dumps(obj, ensure_ascii=False, indent=1)))


def _need_client_id() -> str:
    cid = config.client_id()
    if not cid:
        die("no Spotify Client ID. Run: undertone setup --client-id <ID>")
    return cid


# ------------------------------------------------------------------ commands
def cmd_setup(a):
    import re
    cid = a.client_id.strip()
    if not re.fullmatch(r"[0-9a-fA-F]{32}", cid):
        die("a Spotify Client ID is 32 hexadecimal characters (copy it from your app's settings page)")
    config.update_settings({"client_id": cid})
    print(f"Saved client id. Make sure your Spotify app's Redirect URI is exactly:\n  {config.REDIRECT_URI}")


def cmd_auth(a):
    cid = _need_client_id()
    redirect = config.redirect_uri(a.port)
    url, verifier, state = spotify.auth_url(cid, redirect)
    result: dict = {}
    done = threading.Event()

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            import urllib.parse
            if not self.path.startswith("/callback"):
                self.send_response(404)
                self.end_headers()
                return
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            result.update({k: v[0] for k, v in q.items()})
            ok = "code" in result and result.get("state") == state
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            msg = "Signed in to Undertone. You can close this tab." if ok else "Sign-in failed. Check the terminal."
            self.wfile.write(f"<!doctype html><title>Undertone</title><h2 style='font-family:sans-serif'>{msg}</h2>"
                             .encode())
            done.set()

        def log_message(self, *args):
            pass

    try:
        srv = http.server.HTTPServer(("127.0.0.1", a.port), H)
    except OSError:
        die(f"port {a.port} is busy. If the web app is running, sign in from its Settings page.")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print(f"Redirect URI used: {redirect} (it must be listed in your Spotify app's settings)")
    print("Opening browser for Spotify sign-in. If it doesn't open, visit:\n" + url)
    webbrowser.open(url)
    if not done.wait(timeout=300):
        srv.shutdown()
        die("timed out waiting for Spotify sign-in (5 min)")
    srv.shutdown()
    if result.get("state") != state or "code" not in result:
        die(f"sign-in failed: {result.get('error', 'state mismatch')}")
    try:
        spotify.exchange_code(cid, result["code"], verifier, redirect)
        me = spotify.Spotify().me()
    except spotify.SpotifyError as e:
        die(str(e))
    print(safe(f"Authenticated as: {me.get('display_name') or me.get('id')}"))


def cmd_logout(a):
    spotify.logout()
    print("Signed out (token removed). Your cache is kept; use delete-data to remove it.")


def cmd_sync(a):
    con = storage.connect()
    if a.source and a.source != "spotify":
        from undertone import sources
        try:
            r = sources.get(a.source).sync(con, full=a.full, progress=lambda d, t: print(f"  {d} / {t}", end="\r"))
        except sources.SourceError as e:
            die(safe(str(e)))
        print(f"\nSync done ({sources.SPECS[a.source].label}): {r['new']} new, {r['source_songs']} songs from this source.")
        return
    try:
        r = spotify.sync(con, full=a.full, progress=lambda d, t: print(f"  fetched {d} / {t}", end="\r"),
                         sp=spotify.Spotify(log=lambda m: print(f"  {m}", file=sys.stderr)))
    except spotify.SpotifyError as e:
        die(f"{e}. Run: undertone auth" if isinstance(e, spotify.NotLoggedIn) else str(e))
    if r["unliked"]:
        print(f"\n  {r['unliked']} songs no longer liked (kept in cache, hidden)")
    print(f"\nSync done: {r['new']} new, {r['liked_songs']} liked songs cached.")


def cmd_sources(a):
    from undertone import sources
    con = storage.connect()
    for item in sources.public_list(con, lambda sid: config.redirect_uri() if sid == "spotify"
                                    else f"http://127.0.0.1:{config.REDIRECT_PORT}/callback/{sid}"):
        if item["auth"] == "unsupported":
            print(f"  {item['id']:<10} {item['label']:<20} not supported: {item['unsupported_reason']}")
            continue
        caps = ",".join(k for k in ("library", "create", "cover", "search", "export") if item.get(k))
        state = "connected" if item.get("connected") else ("configured" if item.get("configured") else "not set up")
        flag = " (feature flag)" if item.get("feature_flag") else ""
        print(f"{'*' if item.get('connected') else ' '} {item['id']:<10} {item['label']:<20} {state:<11} "
              f"{item.get('songs', 0):>6} songs  [{caps}]{flag}")
        if item.get("redirect_uri") and not item.get("connected"):
            print(f"      redirect URI: {item['redirect_uri']}")


def cmd_source_config(a):
    import getpass
    from undertone import keystore, sources
    if a.source not in sources.CLASSES:
        die(f"unknown source '{a.source}'")
    import re
    rules = {"client_id": (r"[A-Za-z0-9._-]{8,200}", "that doesn't look like an OAuth client ID"),
             "username": (r"[A-Za-z][\w.-]{1,30}", "that isn't a Last.fm username"),
             "country": (r"[A-Za-z]{2}", "use a 2-letter country code"),
             "team_id": (r"[A-Z0-9]{10}", "the Apple Team ID is 10 capital letters/digits"),
             "key_id": (r"[A-Z0-9]{10}", "the Apple Key ID is 10 capital letters/digits"),
             "storefront": (r"[a-z]{2}", "use a 2-letter storefront like us")}
    patch = {}
    for kv in a.set:
        k, _, v = kv.partition("=")
        if k not in ("client_id", "username", "folder", "country", "team_id", "key_id", "storefront", "music_only",
                     "enabled"):
            die(f"unknown setting '{k}'")
        v = v.strip()
        if a.source == "spotify" and k == "client_id":
            rules_k = (r"[0-9a-fA-F]{32}", "a Spotify Client ID is 32 hexadecimal characters")
        else:
            rules_k = rules.get(k)
        if rules_k and v and not re.fullmatch(rules_k[0], v):
            die(rules_k[1])
        patch[k] = (v.lower() in ("1", "true", "yes", "on")) if k in ("music_only", "enabled") else \
            (v.upper() if k == "country" else v)
    if a.source == "spotify" and "client_id" in patch:
        config.update_settings({"client_id": patch.pop("client_id")})
    if patch.get("folder"):
        p = Path(patch["folder"]).expanduser()
        if not p.is_dir():
            die("that folder doesn't exist")
        patch["folder"] = str(p.resolve())
    if patch:
        sources.save_settings_for(a.source, patch)
    src = sources.get(a.source)
    for name in a.secret:
        if name == "client_secret" and hasattr(src, "TOKEN_URL"):
            keystore.set_key(f"source:{a.source}", getpass.getpass("client secret (hidden): "), src.TOKEN_URL)
        elif name == "api_key" and a.source == "lastfm":
            keystore.set_key("source:lastfm", getpass.getpass("Last.fm API key (hidden): "), sources.lastfm.API)
        elif name == "private_key" and a.source == "apple":
            path = input("path to the MusicKit .p8 file: ").strip()
            pem = Path(path).expanduser().read_text(encoding="utf-8")
            sources.apple.developer_token("ABCDEFGHIJ", "ABCDEFGHIJ", pem)  # validates
            keystore.set_key(sources.apple.KEY_ID, pem, sources.apple.API)
        elif name == "music_user_token" and a.source == "apple":
            keystore.set_key(sources.apple.USER_TOKEN_ID, getpass.getpass("Music User Token (hidden): "),
                             sources.apple.API)
        else:
            die(f"'{name}' isn't a secret of {a.source}")
    print(f"Saved. Status: {'connected' if sources.get(a.source).connected() else 'not connected yet'}")


def cmd_connect(a):
    import urllib.parse
    from undertone import sources
    if a.source == "spotify":
        return cmd_auth(a)
    src = sources.get(a.source, f"http://127.0.0.1:{a.port}/callback/{a.source}")
    if not isinstance(src, sources.base.OAuthSource):
        die(f"{a.source} doesn't use a browser sign-in; see: undertone source-config --help")
    try:
        url, verifier, state = src.auth_url()
    except sources.SourceError as e:
        die(str(e))
    result: dict = {}
    done = threading.Event()

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if not self.path.startswith(f"/callback/{a.source}"):
                self.send_response(404)
                self.end_headers()
                return
            result.update({k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).items()})
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"<!doctype html><title>Undertone</title><h2 style='font-family:sans-serif'>"
                             b"You can close this tab and go back to the terminal.</h2>")
            done.set()

        def log_message(self, *args):
            pass

    try:
        srv = http.server.HTTPServer(("127.0.0.1", a.port), H)
    except OSError:
        die(f"port {a.port} is busy. If the web app is running, connect from Settings > Music sources.")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print(f"Redirect URI used: {src.redirect_uri}\nOpening the {src.spec.label} sign-in in your browser...")
    webbrowser.open(url)
    ok = done.wait(timeout=300)
    srv.shutdown()
    if not ok or result.get("state") != state or "code" not in result:
        die(f"sign-in failed: {safe(result.get('error', 'no answer'))}")
    try:
        src.exchange(result["code"], verifier)
    except sources.SourceError as e:
        die(str(e))
    print(f"Connected to {src.spec.label}.")


def cmd_export(a):
    from undertone import sources
    con = storage.connect()
    ids = [x.strip() for x in Path(a.ids_file).read_text(encoding="utf-8").split() if x.strip()]
    ents = sources.entries(con, ids)
    if a.format == "m3u8":
        text, missing = sources.export_m3u8(a.name, ents, root=sources.music_root())
    else:
        text, missing = sources.export_csv(ents), []
    Path(a.out).write_text(text, encoding="utf-8", newline="\n")
    print(f"Wrote {len(ents) - len(missing)} songs to {a.out}" + (f" ({len(missing)} without a local file)" if missing else ""))


def cmd_lyrics(a):
    con = storage.connect()
    rows = lyrics.pending_rows(con, retry_missing=a.retry_missing, limit=a.limit)
    if not rows:
        print("All liked songs already have cached lyrics results.")
        return
    print(f"Fetching lyrics for {len(rows)} songs ({a.workers} parallel)...")
    use_yt = a.ytmusic or bool(config.load_settings()["lyrics"].get("ytmusic"))
    if use_yt:
        print("Using YouTube Music lyrics too (unofficial API, opted in).")
    use_ne = bool(getattr(a, "netease", False)) or bool(config.load_settings()["lyrics"].get("netease"))
    if use_ne:
        print("Using NetEase lyrics too (unofficial public endpoints, opted in).")
    counts = lyrics.run(con, rows, workers=a.workers, use_ytmusic=use_yt, use_netease=use_ne,
                        progress=lambda d, t, c: print(f"  {d}/{t}  {c}", end="\r") if d % 10 == 0 else None)
    print(f"\nLyrics done: {counts}")


def cmd_set_lyrics(a):
    con = storage.connect()
    if not con.execute("SELECT 1 FROM tracks WHERE id=?", (a.track_id,)).fetchone():
        die(f"unknown track id {a.track_id}")
    text = Path(a.file).read_text(encoding="utf-8") if a.file else ("" if a.instrumental else sys.stdin.read())
    status = "instrumental" if a.instrumental else "found"
    storage.save_lyrics(con, a.track_id, status, a.source, text.strip() or None, 0)
    gone = con.execute("DELETE FROM analysis WHERE track_id=? AND COALESCE(edited,0)=0", (a.track_id,)).rowcount
    con.commit()
    print(f"Stored lyrics for {a.track_id} ({status}); "
          + ("its analysis was reset." if gone else "your edited analysis was kept."))


def cmd_missing(a):
    con = storage.connect()
    rows = con.execute("""SELECT t.id,t.name,t.artists FROM tracks t JOIN lyrics l ON l.track_id=t.id
                          WHERE t.liked=1 AND l.status IN ('not_found','error') ORDER BY t.added_at DESC""").fetchall()
    for r in rows[:a.limit] if a.limit else rows:
        print(safe(f"{r['id']} | {r['name']} | {', '.join(storage.jl(r['artists'], []))}"))
    print(f"# {len(rows)} songs without lyrics", file=sys.stderr)


def cmd_status(a):
    con = storage.connect()
    c = storage.counts(con)
    s = config.load_settings()
    out_json({
        "logged_in": spotify.logged_in(), "client_id_set": bool(config.client_id()),
        "liked_songs": c["liked_songs"], "lyrics": c["lyrics"], "analyzed": c["analyzed"],
        "unanalyzed": c["unanalyzed"], "primary_languages": c["primary_languages"],
        "provider": s["provider"], "data_dir": str(config.data_dir()),
    })


def cmd_export_pending(a):
    con = storage.connect()
    out_json(analysis.export_pending(con, Path(a.out) if a.out else None, a.batch_size, a.max_chars, a.limit,
                                     send_metadata=True if a.titles else None))


def cmd_import_analysis(a):
    con = storage.connect()
    r = analysis.import_results(con, a.files)
    for p in r["problems"]:
        print(f"  {p}")
    extra = f", {r['skipped_edited']} skipped because you edited them" if r.get("skipped_edited") else ""
    print(f"Imported {r['imported']} analyses ({len(r['problems'])} problems{extra}). Still unanalyzed: {r['unanalysed']}")


def _provider(a):
    try:
        return providers.get(getattr(a, "provider", None))
    except providers.ProviderError as e:
        die(str(e))


def cmd_estimate(a):
    con = storage.connect()
    prov = _provider(a)
    est = analysis.estimate(con, prov, limit=a.limit)
    out_json(est)
    if est["cost_usd"] is None and not prov.spec.local:
        print("# no price known for this model; set price_in/price_out in Settings for a cost estimate",
              file=sys.stderr)


def cmd_analyze(a):
    con = storage.connect()
    prov = _provider(a)
    try:
        prov.check_ready()
    except providers.ProviderError as e:
        die(str(e))
    est = analysis.estimate(con, prov, limit=a.limit)
    cost = (f"~${est['cost_usd']:.2f}-{est['cost_usd_high']:.2f}" if est["cost_usd"] is not None else "unknown cost")
    print(f"{est['tracks']} songs in {est['batches']} batches with {prov.spec.label} / {prov.model}: "
          f"~{est['input_tokens']:,} input + ~{est['output_tokens']:,} output tokens, {cost}.")
    if est["skipped_no_lyrics"]:
        print(f"{est['skipped_no_lyrics']} songs have no lyrics and are skipped (enable send_metadata to let the "
              f"AI judge them from title/artist).")
    if not est["tracks"] and not est["instrumental"]:
        print("Nothing to analyse.")
        return
    if not a.yes and sys.stdin.isatty():
        if input("Continue? [y/N] ").strip().lower() not in ("y", "yes"):
            return
    r = analysis.run(con, prov, limit=a.limit, retry_failed=getattr(a, "retry_failed", False),
                     progress=lambda d, t, tot: print(f"  {d}/{t} analysed={tot['analysed']} failed={tot['failed']}",
                                                      end="\r"),
                     log=lambda m: print(f"\n  {m}", file=sys.stderr))
    print()
    out_json({k: v for k, v in r.items()})


def cmd_providers(a):
    s = config.load_settings()
    if a.use:
        try:
            providers.spec(a.use)
        except providers.ProviderError as e:
            die(str(e))
        patch = {"provider": a.use}
        pset = {}
        if a.model:
            pset["model"] = a.model
        if a.base_url:
            pset["base_url"] = a.base_url
        if pset:
            patch["providers"] = {a.use: pset}
        s = config.update_settings(patch)
        print(f"Active provider: {a.use}")
    for p in providers.public_list(s):
        mark = "*" if p["active"] else " "
        key = "key saved" if p["has_key"] else ("no key needed" if not p["needs_key"] else "no key")
        print(f"{mark} {p['id']:<12} {p['label']:<32} model={p['model'] or '-':<22} {key}")


def cmd_set_key(a):
    providers.spec(a.provider)
    key = getpass.getpass(f"API key for {a.provider} (input hidden): ")
    keystore.set_key(a.provider, key)
    print(f"Saved ({keystore.backend_name()}).")


def cmd_catalog(a):
    con = storage.connect()
    try:
        need = catalog.parse_mood_filters(a.mood)
    except ValueError as e:
        die(str(e))
    items, _ = catalog.query(con, langs=a.lang.split(",") if a.lang else None, moods=need, any_mood=a.any_mood,
                             theme=a.theme or "", status="analysed",
                             sort_moods=a.sort.split(",") if a.sort else None)
    if a.format == "json":
        out_json([{
            "id": it["id"], "title": it["title"], "artists": it["artists"], "languages": it["languages"],
            "moods": {k: v for k, v in it["moods"].items() if v}, "themes": it["themes"],
            "summary": it["summary"], "energy": it["energy"], "basis": it["basis"], "confidence": it["confidence"],
        } for it in items])
    else:
        for it in items:
            print(safe(catalog.compact_line(it)))
    print(f"# {len(items)} songs matched", file=sys.stderr)


def cmd_show(a):
    con = storage.connect()
    for tid in a.ids:
        d = catalog.detail(con, tid)
        if not d:
            print(f"== {tid}: not found")
            continue
        print(safe(f"== {d['title']} — {', '.join(d['artists'])}  [{tid}]"))
        print(safe(f"   album: {d['album']} | lyrics: {d['lyrics_status']} ({d['lyrics_source']}) | basis: {d['basis']}"))
        print(safe(f"   langs: {d['languages']} | moods: {d['moods']}"))
        print(safe(f"   themes: {d['themes']}"))
        print(safe(f"   summary: {d['summary']}"))
        if a.lyrics and d["lyrics"]:
            print("   --- lyrics ---")
            print("\n".join(safe(line) for line in d["lyrics"][:a.max_chars].splitlines()))
        print()


def cmd_build(a):
    con = storage.connect()
    res = builder.preview(con, a.request, size=a.size)
    if a.ai:
        prov = _provider(a)
        intent = res["intent"]
        cands = builder.candidates(con, intent)
        try:
            r = builder.refine(prov, a.request, cands, intent["size"],
                               config.load_settings()["analysis"]["send_metadata"])
            res["tracks"], res["name"] = r["tracks"], r["name"] or res["name"]
        except Exception as e:
            print(f"# AI refinement failed ({e}); using the local selection", file=sys.stderr)
    if a.format == "json":
        out_json({"name": res["name"], "intent": res["intent"],
                  "tracks": [{"id": t["id"], "title": t["title"], "artists": t["artists"], "energy": t["energy"],
                              "reasons": [builder.reason_text(r) for r in t.get("reasons", [])]} for t in res["tracks"]]})
    else:
        print(safe(f"# {res['name']}  ({len(res['tracks'])} songs, {res['matched']} matched)"), file=sys.stderr)
        for i, t in enumerate(res["tracks"], 1):
            print(safe(f"{i:>2}. {t['id']} | {t['title']} — {', '.join(t['artists'])} | E{t['energy'] or '?'} | "
                       f"{'; '.join(builder.reason_text(r) for r in t.get('reasons', []))}"))
    if a.ids_out:
        Path(a.ids_out).write_text("\n".join(t["id"] for t in res["tracks"]) + "\n", encoding="utf-8")


def cmd_create_playlist(a):
    src = Path(a.ids_file).read_text(encoding="utf-8") if a.ids_file else " ".join(a.ids or [])
    ids = spotify.parse_track_ids(src)
    if not ids:
        die("no track ids given")
    try:
        r = spotify.create_playlist(a.name, ids, a.description or "Made with Undertone", public=a.public)
    except spotify.SpotifyError as e:
        die(str(e))
    con = storage.connect()
    import time
    con.execute("INSERT INTO playlists(spotify_id,name,description,prompt,track_ids,url,public,cover_set,created_at)"
                " VALUES(?,?,?,?,?,?,?,?,?)", (r["playlist_id"], a.name, a.description or "", "", json.dumps(ids),
                                               r["url"], int(bool(r["public"])), 0, time.time()))
    con.commit()
    out_json(r)


def cmd_delete_data(a):
    if not a.yes:
        if input("Delete all Spotify-derived data (library, lyrics, analysis, history) and sign out? [y/N] ")\
                .strip().lower() not in ("y", "yes"):
            return
    con = storage.connect()
    storage.delete_spotify_data(con)
    spotify.logout()
    print("Deleted. Settings and API keys are kept.")


def cmd_web(a):
    from undertone.web.server import serve, serve_hosted
    if a.hosted or a.check:
        from undertone.web import hosted as hosted_mode
        over = {k: v for k, v in {"base_url": a.base_url, "cf_team": a.cf_team, "cf_aud": a.cf_aud,
                                  "allowed_emails": a.allow_email, "trusted_proxies": a.trusted_proxy,
                                  "hsts": a.hsts}.items() if v is not None}
        cfg = hosted_mode.merged({**config.load_settings()["hosted"], **over})
        if a.save:
            config.update_settings({"hosted": cfg})
            print(f"Saved hosted settings to {config.config_path()}")
        problems = hosted_mode.validate(cfg)
        if a.check:
            for p in problems:
                print(f"  - {p}")
            print("hosted settings OK" if not problems else "hosted settings incomplete")
            sys.exit(1 if problems else 0)
        if a.lan or a.cert or a.allow_host:
            die("--hosted can't be combined with --lan, --cert or --allow-host (TLS is done by the proxy)")
        serve_hosted(cfg, host=a.host, port=a.port)
        return
    if bool(a.cert) != bool(a.key):
        die("--cert and --key go together")
    serve(host=a.host, port=a.port, lan=a.lan, open_browser=not a.no_browser, certfile=a.cert, keyfile=a.key,
          allow_hosts=a.allow_host)


# ---------------------------------------------------------------------- main
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="undertone", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--version", action="version", version=f"undertone {__version__}")
    p.add_argument("--data", help="data directory (default: $UNDERTONE_DATA or the per-user data dir)")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("web", help="start the web app")
    s.add_argument("--lan", action="store_true", help="listen on your local network (pairing code required)")
    s.add_argument("--host", default=None)
    s.add_argument("--port", type=int, default=config.REDIRECT_PORT)
    s.add_argument("--no-browser", action="store_true")
    s.add_argument("--cert", help="TLS certificate (PEM) for HTTPS, e.g. from mkcert")
    s.add_argument("--key", help="TLS private key (PEM)")
    s.add_argument("--allow-host", action="append", default=[],
                   help="extra Host name to accept, e.g. behind tailscale serve (visitors must pair)")
    g = s.add_argument_group("hosted mode (behind a TLS proxy + Cloudflare Access, see docs/DEPLOY.md)")
    g.add_argument("--hosted", action="store_true", help="run in hosted mode")
    g.add_argument("--base-url", help="public https URL, e.g. https://music.example.com")
    g.add_argument("--cf-team", help="Cloudflare Access team domain, e.g. myteam.cloudflareaccess.com")
    g.add_argument("--cf-aud", help="Access application AUD tag")
    g.add_argument("--allow-email", action="append", help="email allowed in (repeatable)")
    g.add_argument("--trusted-proxy", action="append", help="IP/CIDR the proxy connects from (repeatable)")
    g.add_argument("--hsts", action="store_true", default=None, help="send Strict-Transport-Security")
    g.add_argument("--save", action="store_true", help="store these hosted settings in config.json")
    g.add_argument("--check", action="store_true", help="validate the hosted settings and exit")
    s.set_defaults(f=cmd_web)
    s = sub.add_parser("setup")
    s.add_argument("--client-id", required=True)
    s.set_defaults(f=cmd_setup)
    s = sub.add_parser("auth")
    s.add_argument("--port", type=int, default=config.REDIRECT_PORT,
                   help="local port for the redirect (your Spotify app needs http://127.0.0.1:<port>/callback)")
    s.set_defaults(f=cmd_auth)
    sub.add_parser("logout").set_defaults(f=cmd_logout)
    s = sub.add_parser("sync")
    s.add_argument("--full", action="store_true", help="re-read everything and detect un-liked songs")
    s.add_argument("--source", default="spotify",
                   help="spotify (default), youtube, tidal, apple, lastfm or local")
    s.set_defaults(f=cmd_sync)
    s = sub.add_parser("sources", help="list music sources and their status")
    s.set_defaults(f=cmd_sources)
    s = sub.add_parser("source-config", help="configure a music source")
    s.add_argument("source")
    s.add_argument("--set", action="append", default=[], metavar="KEY=VALUE",
                   help="client_id, username, folder, country, team_id, key_id, storefront, music_only, enabled")
    s.add_argument("--secret", action="append", default=[], metavar="NAME",
                   help="prompt for a secret: client_secret, api_key, private_key (path to .p8), music_user_token")
    s.set_defaults(f=cmd_source_config)
    s = sub.add_parser("connect", help="sign in to an OAuth music source (youtube, tidal) in the browser")
    s.add_argument("source")
    s.add_argument("--port", type=int, default=config.REDIRECT_PORT)
    s.set_defaults(f=cmd_connect)
    s = sub.add_parser("export", help="export songs as an M3U8 or CSV playlist (never lyrics)")
    s.add_argument("--format", choices=["m3u8", "csv"], required=True)
    s.add_argument("--name", default="Undertone playlist")
    s.add_argument("--ids-file", required=True, help="one track id per line (e.g. from build --ids-out)")
    s.add_argument("--out", required=True)
    s.set_defaults(f=cmd_export)
    s = sub.add_parser("lyrics")
    s.add_argument("--workers", type=int, default=3)
    s.add_argument("--limit", type=int)
    s.add_argument("--retry-missing", action="store_true")
    s.add_argument("--ytmusic", action="store_true",
                   help="also use YouTube Music lyrics (unofficial ytmusicapi; off unless you opt in)")
    s.add_argument("--netease", action="store_true",
                   help="also use NetEase Cloud Music lyrics (unofficial public endpoints; off unless you opt in)")
    s.set_defaults(f=cmd_lyrics)
    s = sub.add_parser("set-lyrics")
    s.add_argument("track_id")
    s.add_argument("--file")
    s.add_argument("--source", default="manual")
    s.add_argument("--instrumental", action="store_true")
    s.set_defaults(f=cmd_set_lyrics)
    sub.add_parser("status").set_defaults(f=cmd_status)
    s = sub.add_parser("missing")
    s.add_argument("--limit", type=int)
    s.set_defaults(f=cmd_missing)
    for name, fn in (("estimate", cmd_estimate), ("analyze", cmd_analyze)):
        s = sub.add_parser(name)
        s.add_argument("--provider")
        s.add_argument("--limit", type=int)
        if name == "analyze":
            s.add_argument("-y", "--yes", action="store_true", help="don't ask for confirmation")
            s.add_argument("--retry-failed", action="store_true",
                           help="also retry songs that failed 3 times before")
        s.set_defaults(f=fn)
    s = sub.add_parser("providers")
    s.add_argument("--use")
    s.add_argument("--model")
    s.add_argument("--base-url")
    s.set_defaults(f=cmd_providers)
    s = sub.add_parser("set-key")
    s.add_argument("provider")
    s.set_defaults(f=cmd_set_key)
    s = sub.add_parser("export-pending")
    s.add_argument("--batch-size", type=int, default=25)
    s.add_argument("--max-chars", type=int, default=3000)
    s.add_argument("--limit", type=int)
    s.add_argument("--out")
    s.add_argument("--require-lyrics-attempted", action="store_true", default=True)
    s.add_argument("--titles", action="store_true",
                   help="include titles/artists (default: anonymous ids, unless analysis.send_metadata is on)")
    s.set_defaults(f=cmd_export_pending)
    s = sub.add_parser("import-analysis")
    s.add_argument("files", nargs="+", help="result JSON files or a directory of result_*.json")
    s.set_defaults(f=cmd_import_analysis)
    s = sub.add_parser("catalog")
    s.add_argument("--lang", help="comma list of ISO codes, e.g. ar,en")
    s.add_argument("--mood", action="append", help="e.g. sadness>=2 (repeatable; all must match)")
    s.add_argument("--any-mood", action="store_true", help="match if ANY --mood condition holds")
    s.add_argument("--theme", help="substring to match in themes/summary")
    s.add_argument("--sort", help="comma list of moods to rank by, e.g. sadness,heartbreak")
    s.add_argument("--format", choices=["lines", "json"], default="lines")
    s.set_defaults(f=cmd_catalog)
    s = sub.add_parser("show")
    s.add_argument("ids", nargs="+")
    s.add_argument("--lyrics", action="store_true")
    s.add_argument("--max-chars", type=int, default=2500)
    s.set_defaults(f=cmd_show)
    s = sub.add_parser("build")
    s.add_argument("request")
    s.add_argument("--size", type=int)
    s.add_argument("--ai", action="store_true", help="let the configured AI provider pick and order")
    s.add_argument("--provider")
    s.add_argument("--ids-out", help="write the chosen track ids to this file")
    s.add_argument("--format", choices=["lines", "json"], default="lines")
    s.set_defaults(f=cmd_build)
    s = sub.add_parser("create-playlist")
    s.add_argument("--name", required=True)
    s.add_argument("--description")
    s.add_argument("--public", action="store_true")
    s.add_argument("--ids-file")
    s.add_argument("ids", nargs="*")
    s.set_defaults(f=cmd_create_playlist)
    s = sub.add_parser("delete-data")
    s.add_argument("-y", "--yes", action="store_true")
    s.set_defaults(f=cmd_delete_data)
    return p


def legacy_main():
    """The 1.0 command name. Kept for one release."""
    print("warning: the 'moodlist' command is now 'undertone'; 'moodlist' will be removed in 1.2.", file=sys.stderr)
    main()


def main(argv=None):
    import os
    a = build_parser().parse_args(argv)
    if a.data:
        os.environ["UNDERTONE_DATA"] = a.data
    try:
        a.f(a)
    except KeyboardInterrupt:
        die("interrupted", 130)
    except (providers.ProviderError, spotify.SpotifyError, ValueError, OSError) as e:
        if os.environ.get("UNDERTONE_DEBUG") or os.environ.get("MOODLIST_DEBUG"):
            raise
        die(safe(str(e) or type(e).__name__))


if __name__ == "__main__":
    main()
