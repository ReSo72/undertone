# Changelog

## 1.2.1 (2026-12-20)

### Fixed
- Setlist rows on phones: covers no longer overlap the titles and the remove buttons stay in their rows.
- The test suite runs on a clean checkout (CI).

### Removed
- The deprecated `moodlist` command and `moodlist.py` alias (announced in 1.1). Data and keychain migration from moodlist still runs automatically.

### Docs
- New screenshots with covers and synced lyrics, and a centred README header.

## 1.2.0 (2026-12-20)

### Added
- **Album covers** for songs in the library, the song page and setlists. Captured at sync from Spotify (album images), YouTube (video thumbnails), TIDAL (album cover art), Apple Music (artwork template) and Last.fm (ignoring its blank placeholder); local files use their embedded art (mutagen), stored as small files under `<data>/art/local`.
- **Fetch covers** job: fills in covers for songs synced earlier (Spotify 50 per call, YouTube within the daily quota). Runs after each sync and from Status or Settings.
- `GET /api/art/<track id>?s=64|300`: same-origin cover images from a disk cache. Only https URLs from the database on an exact host allowlist (re-checked on every redirect, public DNS answers only), 2 MB cap, image magic bytes checked, LRU cache cap and a negative cache. The page's CSP is unchanged (`img-src 'self'`).
- Settings `covers.enabled` (default on) and `covers.cache_mb` (default 300).
- **Synced lyrics on the song page**: timed lines (tap to copy; the time opens YouTube Music at that moment when the song is there), a *Synced* / *Plain* badge and view switch, the source with a link, *Copy*, *Find lyrics again*, *Wrong lyrics* (remembers the wrong match and tries the next record or source) and a one-song `.lrc` download. Pasted `.lrc` text keeps its times. RTL per line.
- **Lyric sources**: synced LRC from LRCLIB is now stored; `.lrc` files next to local songs; **NetEase Cloud Music** (opt-in, unofficial, read-only); YouTube Music synced lines when available. See docs/SOURCES.md for what was considered and rejected.
- **Song list import** (CSV/TSV from transfer tools or `Artist - Title` lines, under Settings → Music sources → Local music folder; a folder rescan keeps them) and a **Transfer CSV** export for other music services via transfer tools like TuneMyMusic or Soundiiz.
- **Local setup**: detection of Claude Code, Ollama and LM Studio with status, *Test connection*, exact fixes and copy buttons (never probes in hosted mode); local folder check (readable, supported files by type, `.lrc` files, unsupported formats) and Music folder suggestions; numbered phone pairing steps; docs/SETUP-LOCAL.md.


## 1.1.0 (2026-12-19): Renamed to Undertone, multi-platform

### Changed
- **The project is now Undertone** ("Playlists from what your songs mean"):
  - package `undertone`, command `undertone`, source shim `python undertone.py`;
  - `UNDERTONE_DATA` environment variable, and the systemd unit `undertone.service`.
- **Migration from 1.0 is automatic:**
  - the per-user data folder `moodlist` moves to `undertone`, and `moodlist.db` becomes `undertone.db`;
  - keychain entries move to the new namespace;
  - `MOODLIST_DATA` keeps working with a warning;
  - the `moodlist` command and `python moodlist.py` remain as deprecated aliases until 1.2.
- **Library.** Coverage counts songs, not platform copies.
- **Deleting data.** *Delete Spotify data* now removes all imported music data. Per-platform removal is in Settings → Music sources.

### Added
- **Music sources**, the same kind of interface as the AI providers:
  - **YouTube Music** through the official YouTube Data API v3, with your own Google OAuth client (PKCE). Imports liked music and creates playlists, with local quota bookkeeping and clear quota errors.
  - **TIDAL** API v2 (OAuth PKCE): favorite tracks, ISRC matching, playlists.
  - **Apple Music** behind a feature flag (needs Apple Developer membership): an ES256 developer token from your MusicKit key, a Music User Token via MusicKit JS, the library and library playlists.
  - **Last.fm** loved tracks (read-only).
  - **A local music folder**: tags and embedded lyrics via the optional mutagen; M3U8 and CSV export.
- **Duplicate merging.** The same song from several platforms or files is one library item, and lyrics and analysis happen once.
- **Cross-platform playlists.** Send a setlist to any connected platform with a match preview (own copy, then cached match, then ISRC or search). Unmatched songs are listed.
- **UI.** Settings → Music sources; platform badges and a platform filter in the library; a destination picker and export in the builder; a platform step in the wizard.
- **CLI.** `sources`, `source-config`, `connect`, `sync --source`, `export`.
- **Documented as unsupported:** SoundCloud (Artist Pro only).

### Fixed (pre-release review)
- **Duplicates.** Merging is strict: same ISRC, or same main artist + title (noise removed, version words kept) with both durations within 2 s and the same version words. Different ISRCs never merge. Databases grouped by the looser 1.1 rule are regrouped once on start; analyses are kept, and copies that split off are queued for lyrics and analysis. Matching and "already in your library" use the same version check.
- **1.0 keychain entries** are found after the data folder is renamed or moved.
- **Apple Music connect** runs in a sandboxed popup and hands the token back by `postMessage` with a one-time nonce.
- **Local folder:** M3U8 paths are relative to the music folder; paths are hidden from paired devices; control characters are stripped; symlinks and junctions are skipped; disconnecting forgets the folder; hosted mode refuses system folders.
- **TIDAL** requests keep their JSON:API content type. The unused `search.read` scope is gone, and the UI says "unlisted", not "private".
- **YouTube:** read-only by default, write access only when creating playlists; every call and retry counts toward the quota.
- **Matching:** "no match" is cached for 30 days, and there's *Search again*.
- **OAuth:** states expire after 10 minutes and are tied to their platform; refresh errors other than `invalid_grant` keep the sign-in; disconnecting revokes at Google and can forget app credentials.
- **Removing one platform** keeps analyses and lyrics shared with the remaining copies.
- **Other fixes:** tag fields are capped at 500 characters; song links are https only; paging stays on the platform's API host; the CLI validates settings like the web; ID, secret and path fields stay left-to-right in Arabic.
- **Upgrade safety:** the old database is renamed together with its WAL/SHM files, and only when no other process holds it. An old `MOODLIST_DATA` path that was moved to a sibling `undertone` folder is followed.
- **docs/DEPLOY.md** has an exact runbook for upgrading a 1.0 server.


## 1.0.0 (2026-12-19)

First public release. The personal single-file tool became an installable app.

### Added
- **Web app** (`moodlist web`): a local-first PWA with these screens.
  - Setlist builder: live candidate preview as you type, flow ordering, drag and keyboard reordering, generated mood covers, create on Spotify.
  - Library: search and filters.
  - Song detail: RTL-aware lyrics, analysis edit and override, re-analyse.
  - Playlist history.
  - Status: coverage dashboard and background jobs with progress, stop and resume.
  - Settings, plus an onboarding wizard.
- English and Arabic interface with full right-to-left layout. Dark, light and system themes.
- **Phone use:** `--lan` with a pairing code and QR code. Optional HTTPS via `--cert/--key` and `--allow-host` for TLS proxies.
- **Pluggable AI providers:**
  - Anthropic (Claude Sonnet / Opus / Haiku 5.5);
  - OpenAI and compatible presets (OpenRouter, Groq, Together, DeepSeek, Mistral, custom);
  - Google Gemini;
  - Ollama and LM Studio (local);
  - Claude Code subagents (no key).
- **Batched analysis:** structured JSON output, validation and repair, retries with backoff, concurrency limits, a token and cost estimate before running, and resumable jobs.
- **Privacy by default:** the AI sees only lyrics under anonymous ids. Sending titles is opt-in. *Delete Spotify data* removes everything that came from Spotify.
- **Keys** stored in the OS keychain (optional `keyring`) or a 0600 file.
- **New CLI commands:** `web`, `analyze`, `estimate`, `providers`, `set-key`, `build`, `logout`, `delete-data`.
- **Hosted mode** (`moodlist web --hosted`) for use behind a TLS reverse proxy with Cloudflare Access:
  - in-process RS256 verification of the Access JWT (fail closed) and a trusted proxy list;
  - Secure cookies and optional HSTS;
  - an https Spotify redirect URI built from the public base URL;
  - refuses to start when misconfigured.
  - `docs/DEPLOY.md` covers setup, with a hardened systemd unit and a cloudflared ingress example.
- Packaging (`pip`/`pipx install`), Dockerfile, CI workflow, MIT licence, security policy.

### Security (review fixes)
- **Provider keys and URLs:**
  - API keys are bound to the server URL they were saved with and cleared when it changes.
  - Provider URLs are checked against an SSRF policy, again at request time.
  - Provider calls don't follow redirects; responses are size-capped; errors no longer echo bodies.
- **Sessions:**
  - The desktop gets a session only through a launch link; uvicorn ignores forwarded headers.
  - Owner-only actions are enforced server-side.
  - Logout, session list and per-device revoke.
- **Pairing codes** are single-use, expire after 5 minutes, and lockouts are per IP.
- **Request bodies:** the size cap holds for chunked uploads too; NaN and Infinity are rejected.
- **Deleting data:** *Delete Spotify data* also removes batch files, `last_playlist.txt` and the WAL. Optional auto-delete when Spotify access is revoked.
- **Hosted mode:** `__Host-` cookies, HSTS by default, `/0` trusted proxies refused, a grace period for Access keys, clean 403s for malformed tokens.
- **Claude Code skill:** `lyrics-hunter` has no shell or file access, and song text is treated as data.
- **CLI** output is stripped of terminal control characters.
- **Compliance:**
  - YouTube Music lyrics (unofficial API) are opt-in.
  - Hosted mode shows only the opening lyric lines by default.
  - Claude Code batches use anonymous ids.
  - The `playlist-read-private` scope is no longer requested.
- **Supply chain:**
  - Dependency floors include security fixes (Starlette >= 0.49.1, h11 >= 0.16).
  - Hash-locked `requirements/release.txt`.
  - Docker base image pinned by digest.
  - A hardened systemd unit.

### Changed
- `moodlist.py` became a package under `src/moodlist`. `python moodlist.py …` still works from a source checkout, and the Claude Code `/playlist` skill keeps working on the same `data/` cache.
- **SQLite schema** gains `analysis.provider/model/edited/attempts` plus `playlists` and `jobs` tables. Existing databases are upgraded in place; columns are only added.
- **Playlist removal** goes through `DELETE /me/library` (Spotify removed the old `/followers` endpoint in February 2026).
- **New Spotify scope:** sign-in now asks for `ugc-image-upload` so generated covers can be set. Older tokens keep working without covers.
