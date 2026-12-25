<div align="center">
  <img src="docs/logo.png" alt="Undertone" width="120" />
  <h1>Undertone</h1>
  <p><b>Playlists from what your songs mean.</b><br/>
  Lyrics-aware setlists from your own library, in English and Arabic, for Spotify, YouTube Music, TIDAL, Apple Music and local files.</p>

  <p>
    <a href="https://t.me/Eclipse_mods_a"><img alt="Telegram channel" src="https://img.shields.io/badge/Telegram-Announcements-26A5E4?style=for-the-badge&logo=telegram&labelColor=0d0d0d"/></a>
    <a href="https://t.me/EclipseMods_Discussion"><img alt="Telegram group" src="https://img.shields.io/badge/Telegram-Chat-26A5E4?style=for-the-badge&logo=telegram&labelColor=0d0d0d"/></a>
    <a href="https://discord.gg/4WQdnRy5pq"><img alt="Discord" src="https://img.shields.io/badge/Discord-Join-5865F2?style=for-the-badge&logo=discord&labelColor=0d0d0d"/></a>
    <a href="https://ko-fi.com/eclipsemodsdev"><img alt="Support on Ko-fi" src="https://img.shields.io/badge/Ko--fi-Support-FF6433?style=for-the-badge&logo=kofi&labelColor=0d0d0d"/></a>
    <a href="LICENSE"><img alt="License" src="https://img.shields.io/badge/License-MIT-1a1a2e?style=for-the-badge&labelColor=0d0d0d"/></a>
    <img alt="Release 1.2.1" src="https://img.shields.io/badge/Release-1.2.1-FFD23F?style=for-the-badge&labelColor=0d0d0d"/>
    <img alt="Python 3.10+" src="https://img.shields.io/badge/Python-3.10%2B-3776AB?style=for-the-badge&logo=python&logoColor=white&labelColor=0d0d0d"/>
  </p>

  <p>
    <a href="#what-you-get">Features</a> •
    <a href="#music-platforms">Platforms</a> •
    <a href="#quick-start">Quick start</a> •
    <a href="#choosing-an-ai-provider">AI providers</a> •
    <a href="#using-it-on-your-phone">Phone</a> •
    <a href="#hosting-it-cloudflare-access">Hosting</a> •
    <a href="#privacy">Privacy</a> •
    <a href="#licence">Licence</a> •
    <a href="#credits">Credits</a>
  </p>
</div>

![The setlist builder: a prompt at the top, more matches with song covers on the left, and the setlist sheet with covers, an energy line and a generated tape cover on the right](docs/screenshots/build-desktop-dark-en.png)

Undertone reads the lyrics of the songs you love, in any language, and turns a plain request into an ordered playlist on the platform you use.

It imports the music you've liked from:
- Spotify;
- YouTube Music;
- TIDAL;
- Apple Music;
- Last.fm;
- a local music folder;
- song list files (a CSV from a transfer tool such as TuneMyMusic or Soundiiz, or `Artist - Title` lines), for music on other services.

The same song liked in several places is counted once. Undertone then finds lyrics on public lyric sites (or in your files' tags), and has an AI model you choose read each song **once**: languages, 15 mood scores, themes, energy and a one-line summary.

After that you type something like *"Arabic and English songs about missing home, around 30"*. A setlist fills in as you type. You reorder it, name it, and send it to any connected platform, or download it as M3U8 or CSV.

Everything runs on your own computer. It's a local web app that also works on your phone, a CLI, and a Claude Code skill. Undertone was called *moodlist* until 1.1.

Made by [Eclipse Mods](https://eclipsemods.com). Source code and issues: [git.eclipsemods.com/eclipse/undertone](https://git.eclipsemods.com/eclipse/undertone).
Created by **ReSo7200**: [git.eclipsemods.com/ReSo7200](https://git.eclipsemods.com/ReSo7200) · GitHub [ReSo72](https://github.com/ReSo72) · Discord [reso7200](https://discord.com/users/921662483712864306) · Telegram [@abdul00xa](https://t.me/abdul00xa).

<p>
<img src="docs/screenshots/build-mobile-light-ar.png" width="200" alt="The builder on a phone in Arabic (right-to-left), light theme, with song covers in the setlist">
<img src="docs/screenshots/library-mobile-dark-en.png" width="200" alt="The library on a phone: song covers, platform badges and mood tape labels">
<img src="docs/screenshots/status-mobile-dark-en.png" width="200" alt="Status: lyrics and analysis coverage, and the background jobs">
<img src="docs/screenshots/library-empty-mobile-dark-en.png" width="200" alt="The library's empty state when no song matches the search, with a Reset filters button">
</p>

> The screenshots show a **demo library of well-known songs** with their real covers, made by `scripts/make_demo_data.py --real`. It is nobody's own library, and the lyrics in it are placeholder lines. Covers belong to their owners.

## Contents

- [What you get](#what-you-get)
- [Music platforms](#music-platforms)
- [Before you start: Spotify's rules](#before-you-start-spotifys-rules)
- [Quick start](#quick-start) (step by step for Windows, macOS and Linux: [docs/SETUP-LOCAL.md](docs/SETUP-LOCAL.md))
- [Choosing an AI provider](#choosing-an-ai-provider)
- [Using it on your phone](#using-it-on-your-phone)
- [Hosting it (Cloudflare Access)](#hosting-it-cloudflare-access)
- [Command line and Claude Code](#command-line-and-claude-code)
- [Privacy](#privacy)
- [How it works](#how-it-works)
- [Development](#development)
- [Licence](#licence)
- [Credits](#credits)

## What you get

- **Setlist builder.** Describe a playlist in English or Arabic. Matching songs from your library show up instantly, and each one shows why it fits ("sadness 3 · theme: missing home"). The list is ordered for flow: it opens gently, builds, then resolves. You can:
  - drag rows to reorder them, or use the arrow keys;
  - remove songs, or add them back from *More matches*;
  - optionally let your AI judge the candidates and reorder them.
- **Covers.** A generated cover made from the playlist's mood colours, uploaded with the playlist (on Spotify; the other platforms don't accept covers from apps).
- **Album covers.** Songs show their real album or video cover in the library, the song page and the setlist, from Spotify, YouTube Music, TIDAL, Apple Music, Last.fm or the art embedded in your local files. Songs without a cover keep the mood swatch. Covers synced before this feature are filled in by a *Fetch covers* job that runs after each sync (also on Status and in Settings → Analysis).
- **Any platform.** Send the setlist to Spotify, YouTube Music, TIDAL or Apple Music, or download M3U8/CSV. A *Check matches* preview shows what was found on the destination and lists what wasn't.
- **Library.** Search, plus filters for:
  - platform and language;
  - a minimum level per mood, energy and theme;
  - analysis status and edited songs.

  Each song shows badges for every platform it's on.

  ![The library on desktop: filters on the left, and songs with their covers, platform badges, languages, strongest moods and energy](docs/screenshots/library-desktop-dark-en.png)
- **Song detail.**
  - Lyrics, with right-to-left layout for Arabic, Hebrew and Persian. Time-synced lyrics show as a list of timed lines (tap a line to copy it; its time opens the song on YouTube Music at that moment when you have it there), with a *Synced* or *Plain* badge, the source with a link, *Copy*, *Find lyrics again*, *Wrong lyrics* (skips that match and tries the next one) and a one-song `.lrc` download.
  - The analysis, a re-analyse button, and editors for moods, themes, energy and languages. Your edits are never overwritten by bulk analysis.

  <p>
  <img src="docs/screenshots/song-desktop-dark-en.png" width="420" alt="A song page: the cover, synced lyrics with a time for each line, the lyrics tools and the analysis editor">
  <img src="docs/screenshots/song-arabic-desktop-light-ar.png" width="420" alt="An Arabic song page in the Arabic UI (right-to-left), light theme, with its cover and synced lyrics">
  </p>
- **Status.**
  - Coverage dashboard (lyrics found, analysed, by basis, languages, mood distribution).
  - Background jobs (sync, lyrics, analysis) with live progress, stop and resume.
  - A token and cost estimate before you analyse anything.
- **Settings.**
  - AI providers and models, analysis batch size and concurrency.
  - English or Arabic UI (full RTL), dark, light or system theme.
  - Phone pairing, Spotify sign-in, and deleting your data.
- **Onboarding wizard.** Walks through creating your Spotify app (with a copyable redirect URI), signing in, choosing an AI provider and the first sync.
- **The rest.**
  - Installable PWA with an offline app shell. Keyboard accessible.
  - Works down to 360 px wide.
  - Nothing is loaded from a CDN, and the Content Security Policy is strict.

## Music platforms

| Platform | Import library | Create playlists | Cover | Find songs from elsewhere | What you need |
|---|---|---|---|---|---|
| **Spotify** | Liked Songs | yes | yes | ISRC, then title/artist | Your own Spotify app (Client ID). The app owner needs Premium; up to 5 extra users. |
| **YouTube Music** | Liked music (official YouTube Data API v3) | yes | no (API limit) | search (100/day) | Your own Google Cloud OAuth client. |
| **TIDAL** | Favorite tracks (TIDAL API v2) | yes | no (apps can't upload artwork) | ISRC | Your own app at developer.tidal.com (THIRD_PARTY tier). |
| **Apple Music** | Library songs | yes (library playlists) | no | ISRC, then catalog search | **Apple Developer Program membership**: Team ID, MusicKit key (.p8), Music User Token. Behind a feature flag. |
| **Last.fm** | Loved tracks | no (read-only) | no | no | An API key and your username. |
| **Local folder** | Audio files (tags + embedded lyrics with `undertone[local]`), and song list files | export M3U8 / CSV / transfer CSV | no | no | A folder path (not needed for song list files). Works offline. |
| SoundCloud | not supported | | | | API keys only for Artist Pro subscribers. |

**How it ties together**
- **Duplicates merge, carefully.** Two copies become **one library item** only when they are surely the same recording:
  - the same ISRC (copies with different ISRCs never merge); or
  - the same main artist and title, ignoring only noise like "(Official Video)", "feat." or "- Topic", with both durations known and within 2 seconds, and the same version words. "Live", "Acoustic", "Remix", "Sped Up", "Remastered" and the like keep songs apart.

  Lyrics and AI analysis happen once per item. Untagged files without an artist or duration stay separate.
- **Matching across platforms.** When you send a playlist somewhere, Undertone tries three things in order:
  1. use the platform's own copy of each song (if you liked it there too);
  2. reuse an earlier match;
  3. search the destination, by ISRC first.

  Matches are cached. A different version (a remix for the original) never counts as a match. Unmatched songs are listed, never silently swapped for something else; "no match" is remembered for 30 days, and *Check matches → Search again* retries them now.

<p>
<img src="docs/screenshots/sources-desktop-dark-en.png" width="420" alt="Settings, Music sources: each platform with its status, song count and, for YouTube Music, the redirect URI, client ID, quota and connect buttons">
<img src="docs/screenshots/build-dest-mobile-light-ar.png" width="200" alt="The builder on a phone in Arabic, sending the setlist to YouTube Music">
</p>

Set platforms up in **Settings → Music sources**. Every OAuth platform shows the exact redirect URI to register. Locally that's `http://127.0.0.1:8888/callback/<platform>`; hosted, it's `https://<your host>/callback/<platform>`.

**Spotify**
1. Create an app at developer.spotify.com/dashboard.
2. Set the Redirect URI to `http://127.0.0.1:8888/callback`, or `https://<host>/callback` when hosted.
3. Tick Web API.
4. Copy the Client ID.

**YouTube Music**
1. In [Google Cloud Console](https://console.cloud.google.com/), create a project and enable **YouTube Data API v3**.
2. Configure the OAuth consent screen (External, add yourself as a test user).
3. Create credentials → **OAuth client ID**:
   - **Desktop app** when you run Undertone locally (loopback redirect).
   - **Web application** when hosted; add `https://<host>/callback/youtube` as an authorised redirect URI.
4. Paste the client ID and client secret in Settings → Music sources → YouTube Music. Google still asks for the secret.
5. Connect, then *Sync now*. Only the Music category is imported unless you untick that. Connecting asks for read-only access; Undertone asks for permission to create playlists only when you first send one to YouTube (*Allow creating playlists*).

Daily quota: 10,000 units per project. Creating a playlist costs 50 units and each added song 50, so about 190 songs a day. Matching uses `search.list`, which Google meters separately at 100 calls a day, plus one unit per search for the video details. Undertone counts every call, including retries and failures, and refuses a playlist that wouldn't fit, rather than failing halfway.

**TIDAL**
1. Create an app at [developer.tidal.com/dashboard](https://developer.tidal.com/dashboard) with redirect URI `http://127.0.0.1:8888/callback/tidal` (or the hosted one).
2. Paste the client ID (and the secret, if your app has one).
3. Connect.

Playlists Undertone creates on TIDAL are *unlisted* (anyone with the link can open them) unless you tick Public; the TIDAL API has no private playlists. Matching to TIDAL uses ISRCs, so songs without one stay unmatched.

**Apple Music** (needs a paid Apple Developer Program membership)
1. In your developer account, create a **MusicKit** key and download the `.p8`. Note the **Key ID** and your **Team ID**.
2. Install the extra: `pip install "undertone[apple]"`.
3. Settings → Music sources → Apple Music: turn it on, then paste Team ID, Key ID and the `.p8` contents.
4. Connect. This opens a small sandboxed window that loads Apple's MusicKit JS (only that window may load Apple's script) and hands your Music User Token back to Settings. You can also paste a token.

**Last.fm**: [create an API account](https://www.last.fm/api/account/create), then paste the API key and your username. Last.fm data has no durations or ISRCs, so its songs match by title and artist.

**Local folder**: enter the folder's full path (or pick the suggested Music folder), press *Check folder* to see how many songs Undertone can read, then *Scan now* (*Rescan* later). An `.lrc` file with the same name next to a song gives synced lyrics. With `pip install "undertone[local]"` (mutagen), titles, artists, albums, ISRCs and **embedded lyrics** are read from tags. Without it, `Artist - Title.ext` file names are used. Exports never include lyrics, and CSV cells are protected against spreadsheet formula injection.

**Song list files** (music on other services): export your songs or a playlist with a transfer tool (TuneMyMusic, Soundiiz, FreeYourMusic, Exportify...) as CSV, or write `Artist - Title` lines, and pick the file in Settings → Music sources → Local music folder → *Import a song list file*. CSV or TSV with a title/track column; artist, album, ISRC and length are used when present. Up to 4 MB, parsed on your computer; imported songs merge with your other platforms by the usual strict rules, a folder rescan keeps them, and a new file replaces the songs of the previous one. To get a playlist **into** another service, download a *Transfer CSV* on Build and import it with one of those tools.

**CLI equivalents**
```bash
undertone sources
undertone source-config youtube --set client_id=XXX.apps.googleusercontent.com --secret client_secret
undertone connect youtube
undertone sync --source youtube
undertone source-config local --set folder=/home/me/Music && undertone sync --source local
undertone build "calm songs for a rainy night" --ids-out ids.txt && undertone export --format m3u8 --ids-file ids.txt --out rain.m3u8
```

## Before you start: Spotify's rules

Undertone is a **personal, non-commercial tool**. Each user registers their **own** Spotify app and runs Undertone on their own machine. Please read this section; the rules affect how you may use it.

- **Your own Spotify app.** You need one, and in Spotify's *personal* access tier the app owner needs **Spotify Premium**. Besides you, up to **five** people you add under *User Management* can use your app. No client secret is used (PKCE).
- **Not affiliated with Spotify.** Undertone is not affiliated with or endorsed by Spotify. "Spotify" is a trademark of Spotify AB.
  - Undertone ships no Spotify logo files. Links back to Spotify use Spotify's wording ("OPEN SPOTIFY").
  - Spotify's design guidelines ask apps that show Spotify metadata to show the Spotify logo. If you redistribute Undertone, add the official logo from [developer.spotify.com/documentation/design](https://developer.spotify.com/documentation/design) under its terms.
- **Lyrics, AI and caching.** The current [Spotify Developer Policy](https://developer.spotify.com/policy) and [Developer Terms](https://developer.spotify.com/terms) restrict:
  - combining Spotify content with content from other services such as lyrics;
  - analysing Spotify content or ingesting it into machine-learning or AI models;
  - storing Spotify content beyond what the app needs to run.

  Undertone is built to keep Spotify data out of the AI path:
  - By default the AI provider sees **only lyrics from public lyric sites**, keyed by an anonymous per-request id, never titles or artists. Sending titles is an explicit opt-in under Settings → Analysis.
  - Lyrics come from your files' tags, LRCLIB and lyrics.ovh (YouTube Music lyrics only if you opt in), never from Spotify. Undertone never touches audio.
  - *Delete Spotify data* (Settings, or `undertone delete-data`) removes everything that came from Spotify and signs you out. Spotify requires this kind of removal within five days of disconnecting.

  The product still pairs lyrics with your Liked Songs. **Decide for yourself whether your use complies with Spotify's current terms.** This project gives no legal advice.

**Other platforms.** The same idea applies everywhere:
- **Your own credentials.** Each user brings their own developer credentials (Google Cloud OAuth client, TIDAL app, Apple MusicKit key, Last.fm API key) and agrees to that platform's developer terms: the [YouTube API Services Terms](https://developers.google.com/youtube/terms/api-services-terms-of-service), TIDAL's developer terms, the Apple Developer Program License Agreement, and Last.fm's API terms.
- **No audio.** Undertone only reads your own library data and writes playlists you ask for.
- **Neutral wording.** It uses each platform's name in plain text and isn't affiliated with any of them.

## Quick start

You need Python 3.10 or newer.

```bash
pipx install "undertone[keyring] @ git+<this repository's URL>"   # or: pip install ".[keyring]" from a checkout
undertone web
```

`undertone web` prints a **launch link** (`http://127.0.0.1:8888/?token=…`) and opens it. That link is what signs your browser in; nothing else on your computer gets in just for being local. If the browser didn't open, copy the link from the terminal. The onboarding wizard then takes you through the rest:

1. **Create a Spotify app** at [developer.spotify.com/dashboard](https://developer.spotify.com/dashboard):
   - Set the Redirect URI to exactly `http://127.0.0.1:8888/callback`.
   - Tick **Web API**.
   - Copy the **Client ID**.
2. **Sign in with Spotify.** This must happen on the computer running Undertone, because Spotify redirects to `127.0.0.1`.
3. **Choose an AI provider** and paste its key, or pick a local model.
4. **Sync, fetch lyrics, analyse.** These run in the background; you see the estimated cost before analysis starts.

Optional extras:

- `keyring`: keeps API keys in your OS keychain. Without it, keys go to a `0600` file in the data folder.
- `local` (`mutagen`): tags and embedded lyrics for the local music folder.
- `apple` (`cryptography`): signs Apple Music developer tokens.
- `lyrics` (`ytmusicapi`): YouTube Music lyrics. It lifts lyrics coverage a lot for Arabic and Russian, but it's an **unofficial** API. It's off by default; turn it on with `undertone lyrics --ytmusic` or `lyrics.ytmusic` in the settings.
- NetEase Cloud Music lyrics need no extra package but are also **unofficial** (public web endpoints, read-only, no account): strong for Chinese, Japanese and Korean songs, with timings. Off by default; `undertone lyrics --netease` or Settings → Analysis.

**Reproducible install** (releases): `pip install --require-hashes -r requirements/release.txt && pip install --no-deps .`

**Data folder.** It defaults to `%APPDATA%\undertone` on Windows, `~/Library/Application Support/undertone` on macOS, and `~/.local/share/undertone` on Linux. Override it with `UNDERTONE_DATA=/path` or `undertone --data /path …`. A source checkout run as `python undertone.py …` uses `./data`.

**Upgrading from moodlist (1.0).** Your data moves automatically on first start:
- the `moodlist` data folder becomes `undertone`;
- `moodlist.db` becomes `undertone.db`;
- keychain entries move to the new name;
- `MOODLIST_DATA` still works, with a warning.

The old `moodlist` command and `moodlist.py` were removed in 1.2. Moving your data and keychain entries over from moodlist still happens by itself.

**Docker (Linux).** Host networking keeps the loopback-only security model and the Spotify redirect working:

```bash
docker build -t undertone .
docker run --rm --network host -v undertone-data:/data undertone
```

## Choosing an AI provider

| Provider | Key | Runs where | Notes |
|---|---|---|---|
| **Anthropic (Claude)** | yes | cloud | Default. Models `claude-sonnet-5-5` (default), `claude-opus-5-5`, `claude-haiku-5-5`. Strong with Arabic dialects and poetry. Structured JSON output. Built-in prices for the cost estimate. |
| **OpenAI** | yes | cloud | Any chat model; "Load models" lists what your key can use. |
| **OpenRouter, Groq, Together, DeepSeek, Mistral** | yes | cloud | OpenAI-compatible presets with their base URLs filled in. |
| **Google Gemini** | yes | cloud | JSON mode via `responseMimeType`. The key goes in a header, never in the URL. |
| **Ollama** | no | this computer | Start Ollama, then pick a model you've pulled (`ollama pull qwen3:8b` is a good small one for Arabic and English). Nothing leaves your machine. |
| **LM Studio** | no | this computer | Start its local server (Developer → Start server, default `http://127.0.0.1:1234/v1`) and load a model. |
| **Other OpenAI-compatible** | optional | anywhere | Any `/v1/chat/completions` server. Plain `http` is only accepted for local or LAN addresses. |
| **Claude Code subagents** | no | Claude Code | No API key. Export batches, let the `/playlist` skill's `lyric-analyst` agents analyse them, then import (see below). |

**Settings → AI provider → On this computer** checks Claude Code, Ollama and LM Studio for you: *Detected*, *Not running* or *Not installed*, with *Test connection*, the exact fix and a copy button, and *Use <model>* to switch in one click. A hosted Undertone doesn't look (these need the machine running Undertone) and never touches your network. Step by step: [docs/SETUP-LOCAL.md](docs/SETUP-LOCAL.md).

<img src="docs/screenshots/local-setup-desktop-dark-en.png" width="560" alt="Settings, AI provider, On this computer: Claude Code and Ollama detected (with Use buttons for each model), LM Studio not running with the command to start it">

How analysis calls behave:

- **Batches and validation.** Songs go in batches (default 20 per request, 2 in parallel). Replies are validated and repaired: code fences and stray prose are stripped, values clamped, unknown ids dropped. Songs a model skips are retried one by one.
- **Retries.** Rate limits and 5xx errors back off exponentially, honouring `Retry-After`.
- **Resumable.** Progress is saved after every batch, so you can stop and resume at any time.
- **Cost estimate.** Shown before you start. It uses known prices (Anthropic), prices you enter in Settings, or $0 for local models.

**Server URLs and keys.**
- **Each key is tied to the server URL it was saved with.** Change the URL and the key is cleared, so a stored key can never be sent somewhere new. Provider calls never follow redirects.
- **Allowed server addresses:**
  - Cloud presets need `https` and a public address.
  - `localhost` is only accepted for the Ollama and LM Studio presets.
  - LAN addresses are only accepted for local model servers.
  - Cloud metadata and link-local addresses are always refused.
  - In hosted mode, only public addresses are allowed.

**Keys** live in your OS keychain, or a private file in the data folder. They are only sent to the provider they belong to, never returned by the web API and never logged.

## Using it on your phone

1. On the computer, start Undertone in LAN mode:
   ```bash
   undertone web --lan
   ```
   The terminal (and *Settings → Phone*) shows a **pairing code** and a **QR code**.
2. Connect the phone to the same Wi-Fi and scan the QR code, or open the printed address (e.g. `http://192.168.1.20:8888`) and type the code. **Codes work once and expire after 5 minutes**; *Settings → Phone* on the computer always shows a fresh one. Pairing lasts 30 days, and you can unpair a single device or every phone.
3. Use the app in the phone's browser: build, browse, edit and create playlists.

A paired phone is a guest, not the owner. These stay on the computer: signing in to Spotify, the Client ID, API keys and server URLs, the privacy switches (sending titles, YouTube Music, auto-delete), and *Delete Spotify data*.

**Installing it as an app (Android).** Chrome only installs a full standalone PWA with an offline shell from a secure origin. Over plain `http://192.168.x.x` you get *Add to Home screen* as a shortcut. For a real install, pick one:

- **mkcert:**
  1. Run `mkcert -install` and `mkcert 192.168.1.20` on the computer.
  2. Copy `rootCA.pem` to the phone and install it under *Settings → Security → Encryption & credentials → Install a certificate → CA certificate*.
  3. Run `undertone web --lan --cert 192.168.1.20.pem --key 192.168.1.20-key.pem` and open `https://192.168.1.20:8888`.
- **Tailscale:** run `tailscale serve 8888`, which gives the computer a trusted `https://<name>.ts.net` address, and start Undertone with `undertone web --allow-host <name>.ts.net`. Visitors through the proxy always have to pair.
- **Quick test only:** in Chrome on the phone, open `chrome://flags/#unsafely-treat-insecure-origin-as-secure`, add `http://192.168.1.20:8888`, and restart Chrome.

Then open the site in Chrome, tap ⋮ → **Install app**, and pair once.

## Hosting it (Cloudflare Access)

To use Undertone from anywhere, run it on your own server in **hosted mode**, behind a Cloudflare Tunnel and Cloudflare Access:

```bash
undertone web --hosted --base-url https://music.example.com --cf-team <team>.cloudflareaccess.com \
  --cf-aud <Access AUD tag> --allow-email you@example.com --save
```

Hosted mode **refuses to start** without Cloudflare Access configured. On every request it checks two things:

- the connection comes from a trusted proxy;
- the Access JWT is valid (signature, audience, issuer, expiry and your email).

On top of that it keeps its own Secure session cookie and CSRF protection.

Spotify needs an https redirect URI here. Add **`https://music.example.com/callback`** (your base URL + `/callback`) to your Spotify app's Redirect URIs.

The full guide, with a hardened systemd unit and a cloudflared ingress example, is in [docs/DEPLOY.md](docs/DEPLOY.md).

## Command line and Claude Code

The CLI uses the same core as the web app:

```bash
undertone setup --client-id <ID>        # once
undertone auth                          # sign in (browser)
undertone sync && undertone lyrics       # library + lyrics, incremental
undertone providers --use ollama --model qwen3   # or: undertone set-key anthropic
undertone estimate && undertone analyze  # shows the estimate, asks before spending
undertone build "arabic and english songs about missing home, 30" --ai --ids-out ids.txt
undertone create-playlist --name "Missing home" --ids-file ids.txt
undertone catalog --lang ar,en --mood "sadness>=2" --any-mood --sort sadness
undertone status | missing | show ID --lyrics | set-lyrics ID --file f.txt | delete-data
```

From a source checkout, `python undertone.py <command>` works the same and keeps its data in `./data`.

**Claude Code mode (no API key).** Open the project in Claude Code and run `/playlist <what you want>`. The skill in `.claude/skills/playlist` drives the whole flow:

1. It runs `export-pending`.
2. Parallel `lyric-analyst` subagents write `result_*.json` files.
3. `import-analysis` stores the results.
4. Claude picks and orders the playlist.

The web app can do the export and import steps from *Status* when the active provider is *Claude Code*. Batch files use anonymous song ids and contain only lyrics, unless you allow titles (`export-pending --titles`, or the *send titles* setting). The skill's agents treat song text as data, never as instructions: `lyrics-hunter` has no shell or file access, and only returns text.

## Privacy

- **Local storage.** Your library, lyrics, analysis, settings, platform sign-ins (`tokens/`, 0600) and keys stay on your computer, in the data folder.
- **No other servers.** Undertone has no server of its own, no telemetry and no analytics.
- **Network requests** go only to:
  - the music platforms you connect, for your library and playlists (each with your own developer app);
  - the lyric sites, to look songs up;
  - the AI provider you chose, only when you run analysis or refine a playlist;
  - the platforms' image servers (for example `i.scdn.co`, `i.ytimg.com`, `resources.tidal.com`, `*.mzstatic.com`), from the Undertone server only, to download album covers. Your browser loads covers from Undertone itself (`/api/art/…`), never from those hosts. Images are cached in `<data>/art` (300 MB by default, `covers.cache_mb`). Turn covers off in Settings → Analysis (`covers.enabled`) and no images are downloaded.
- **Lyrics** are fetched for your personal reading and analysis. The app never publishes or bulk-exports them; the only way out is a one-song `.lrc` download on the song page, for your own player (off in hosted mode unless the owner turns on the full view). The song page shows them only to you.
- **Access.**
  - The web server listens on `127.0.0.1` only, and even there a browser needs the launch link.
  - LAN mode is opt-in and needs a pairing code (single-use, 5 minutes).
  - Other websites can't drive it: the server checks the Host header, uses SameSite=Strict cookies, a CSRF token and an Origin check.
  - Details in [SECURITY.md](SECURITY.md).
- **Exports.** Lyrics are never part of any export or the library API. Batches for Claude Code use anonymous song ids, with no titles or artists unless you allow sending titles.
- **Disconnecting a platform** forgets its sign-in. You can also remove the songs imported from it.
- **Hosted mode** shows only the first few lines of a song's lyrics unless the owner turns on the full view (`lyrics.full_view_hosted`).

## How it works

```
Spotify · YouTube Music · TIDAL · Apple Music · Last.fm · music folder · song lists ─sync─▶ SQLite (data/undertone.db)
                         duplicates across platforms merge into one song (artist + cleaned title)
file tags / .lrc files → LRCLIB → (NetEase, YouTube Music if opted in) → lyrics.ovh ─▶ lyrics + timings (once per song)
AI provider (batched, validated) ─▶ analysis: languages, 15 moods 0-3, themes, energy, summary
"describe a playlist" ─▶ local intent parser (EN + AR) ─▶ scored candidates ─▶ flow ordering
                       └▶ optional AI pass: judge, pick, order, name
setlist ─▶ match on the destination (own copy → cached match → ISRC/search) ─▶ create there, or M3U8/CSV
```

```
src/undertone/
  config.py storage.py net.py        paths/settings, SQLite schema + migrations, HTTP with a test seam
  spotify.py lyrics.py               PKCE sign-in, sync, playlists; lyric lookups
  analysis.py builder.py catalog.py  prompts, validation/repair, estimates; request parsing, scoring, ordering; queries
  providers/                         AI provider interface + Anthropic / OpenAI-compatible / Gemini / Claude Code
  sources/ match.py                  music source interface + Spotify / YouTube / TIDAL / Apple / Last.fm / local;
                                     duplicate grouping and cross-platform matching
  keystore.py jobs.py                API keys (keyring or 0600 file); background jobs with progress and resume
  cli.py                             the command line
  web/                               Starlette app, security (pairing, CSRF, CSP), static PWA (no build step)
```

**Why Starlette and no front-end build step?**

- Starlette, uvicorn and segno are small, well-known pure-Python dependencies. They give a real ASGI server and a QR code for pairing.
- The UI is plain ES modules and CSS, so `pip install` users never need Node, and what ships is what's in the repo.
- The core (sync, lyrics, analysis, providers) uses only the standard library.

## Development

```bash
python -m venv .venv && .venv/bin/pip install -e ".[all,dev]"
python -m playwright install chromium          # for the browser smoke test (optional)
pytest                                         # unit, API and headless-browser tests
python scripts/make_demo_data.py demo-data --multi --real   # demo library of well-known songs (or --multi --covers --lrc: invented songs, no internet needed)
UNDERTONE_DATA=demo-data UNDERTONE_LAUNCH_TOKEN=shots undertone web --port 8899
UNDERTONE_LAUNCH_TOKEN=shots python scripts/screenshots.py http://127.0.0.1:8899 docs/screenshots --readme   # the README set
```

See [CONTRIBUTING.md](CONTRIBUTING.md). Tests never call real services: HTTP is faked at `undertone.net.transport`.

How lyric sources and platforms were chosen (and which were rejected): [docs/SOURCES.md](docs/SOURCES.md).

## Licence

Made by [Eclipse Mods](https://eclipsemods.com), created by ReSo7200. MIT, see [LICENSE](LICENSE). Bundled fonts: Readex Pro, Big Shoulders Display and Lalezar, under the SIL Open Font License (`src/undertone/web/static/fonts/OFL-*.txt`).

## Credits

**Undertone** is made by [Eclipse Mods](https://eclipsemods.com) and created by **ReSo7200**.

| | |
|---|---|
| Website | [eclipsemods.com](https://eclipsemods.com) |
| Source code | [git.eclipsemods.com/eclipse/undertone](https://git.eclipsemods.com/eclipse/undertone) · [github.com/ReSo72/undertone](https://github.com/ReSo72/undertone) |
| ReSo7200 | [Eclipse Git](https://git.eclipsemods.com/ReSo7200) · [GitHub](https://github.com/ReSo72) · [Discord](https://discord.com/users/921662483712864306) · [Telegram](https://t.me/abdul00xa) |
| Community | [Discord server](https://discord.gg/4WQdnRy5pq) · [Telegram group](https://t.me/EclipseMods_Discussion) · [Telegram channel](https://t.me/Eclipse_mods_a) |
| Support | [Ko-fi](https://ko-fi.com/eclipsemodsdev) |

The same links are in the app under **Settings → About**.
