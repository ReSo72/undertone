# Lyric sources and music platforms: what we use and why

Checked in December 2026. Rule: official or open APIs first; anything unofficial is opt-in, read-only, documented, and never needed for Undertone to work. Matching stays strict everywhere (same main artist, matching title, durations within a few seconds when both are known, and never a different version such as live or remix), and every song records where its lyrics came from.

## Lyrics

| Source | Used | Why |
|---|---|---|
| **Your files** (embedded tags, `Song.lrc` next to `Song.mp3`) | yes, first | Yours, offline. `.lrc` files give synced lyrics. |
| **LRCLIB** (lrclib.net) | yes, default | Open database and API, no key, plain and time-synced (LRC) lyrics, includes Arabic contributions. |
| **NetEase Cloud Music** | opt-in (off by default) | Public web endpoints (`music.163.com/api/search/get`, `/api/song/lyric`): unofficial, read-only, no account. Synced LRC with very good coverage for Chinese, Japanese and Korean songs and some Western and Arabic catalogue. Credit lines ("作词 : …") and "instrumental" markers are removed. |
| **YouTube Music** (ytmusicapi) | opt-in (off by default) | Unofficial package; lyrics licensed from LyricFind, strong for Arabic and Russian. Uses time-synced lines when the package returns them. |
| **lyrics.ovh** | yes, last | Free public API, plain lyrics. |
| Musixmatch | **no** | The official API's free plan returns only 30% of the lyrics and no synced lyrics; full or synced lyrics need a paid commercial licence. Unofficial "community key" wrappers are against its terms. |
| Genius | **no** | The official API has no lyrics; scraping its pages is against its terms. |
| Apple Music / Spotify lyrics | **no** | Not in their public APIs (private endpoints or special entitlements). |
| QQ Music, Kugou, Megalobiz and other scrapers | **no** | Unofficial and overlapping NetEase, or page scraping. |

*Wrong lyrics* on the song page stores the record it came from (`lrclib:123`, `netease:456`, `lyrics.ovh`…) as wrong for that song; the next lookup skips it and tries the next record or source.

## Platforms

### Not supported

- Considered and not supported: Deezer (new apps paused, API terms), Anghami (no public API).
- Music on services Undertone can't read: import a song list file (a transfer tool's CSV, or `Artist - Title` lines) under the local music folder source, and send playlists back as a transfer CSV (TuneMyMusic, Soundiiz, FreeYourMusic import it).

### SoundCloud

- SoundCloud: API credentials only for Artist Pro subscribers; stays unsupported.
