# Security

Undertone runs on your own computer, or on your own server in hosted mode. It holds your Spotify sign-in and any AI provider keys you add. This page describes how it protects them and how to report a problem.

## Reporting a vulnerability

Please report security problems privately to the maintainer, through the repository host's private security advisory feature or by direct message. Don't open a public issue. Include steps to reproduce and the version (`undertone --version`). You should get a reply within a week.

## Who can do what

| | Owner | Paired phone (LAN) |
|---|---|---|
| Browse, build and create playlists, edit analysis, run jobs | yes | yes |
| Spotify sign-in and sign-out, Client ID | yes | no |
| Connect, configure or disconnect any music source (OAuth clients and secrets, API keys, Apple keys, music folder) | yes | no |
| API keys, provider server URLs, prices, provider tests and model lists | yes | no |
| Privacy switches (send titles, YouTube Music lyrics, hosted full lyrics, auto-delete on revoke) | yes | no |
| Delete Spotify data; list or revoke sessions; pairing codes | yes | no |

- **Locally**, the *owner* is the browser that opened the launch link, used from the same machine.
- **In hosted mode**, everyone who passes Cloudflare Access and is on `allowed_emails` is an owner, so treat those people as co-owners.

## Local and LAN modes

**Network exposure**
- **Default.** `undertone web` listens on `127.0.0.1` only, and refuses to bind anything else unless you pass `--lan`.
- **Launch link.** Being on loopback is not enough to get in. A browser gets a session only by opening the launch link that `undertone web` prints and opens (`http://127.0.0.1:8888/?token=…`, Jupyter-style).
  - The token is random per run. It is only accepted from a loopback peer that addressed a loopback Host, and it is removed from the URL by a redirect.
  - Plain page loads never create sessions.
- **Forwarded headers.** uvicorn runs with `proxy_headers=False`, so `X-Forwarded-For` and `X-Forwarded-Host` can't make a remote request look local.
- **Reverse proxies.** Hosts added with `--allow-host` (e.g. `tailscale serve`) never get automatic sessions; visitors through them must pair.
- **LAN mode** (`--lan`): other devices must pair with a code from an unambiguous 31-symbol alphabet.
  - Each code works **once** and **expires after 5 minutes**. The desktop always shows a fresh one.
  - Failed attempts are limited **per IP** (10 in 10 minutes). The failure table is bounded, and the code is replaced after 50 failures overall, so a guesser can't lock the owner out.
- **Host allowlist.** Requests with any other `Host` header get `421`. This blocks DNS rebinding.
- **Plain HTTP on the LAN.** Without `--cert/--key`, traffic on your Wi-Fi is plain HTTP. Use HTTPS (README, *Using it on your phone*) on networks you don't trust.

**Sessions and CSRF**
- **Session cookie.** 256-bit random, `HttpOnly`, `SameSite=Strict`. Over HTTPS it is `Secure` and uses the `__Host-` prefix.
- **Storage.** Only a SHA-256 hash is stored (`sessions.json`, mode 0600). Expired sessions are pruned, and sessions expire after 30 days.
- **Logout and revocation.** `POST /api/session/logout` ends the current session. The owner can list sessions (`GET /api/sessions`) and revoke a single device (`DELETE /api/sessions/{id}`).
- **Changing requests.** Every request that changes state needs both a double-submit CSRF token bound to the session and an `Origin` matching an allowed host.

**Request handling**
- **Body cap.** Bodies are capped at 1.5 MB, enforced while streaming, so chunked uploads without `Content-Length` are cut off too.
- **Strict JSON.** `NaN` and `Infinity` are rejected.
- **Validated inputs.** Track ids are validated, and cover uploads must be JPEGs under 256 KB.

**Browser hardening**
- **CSP:** `default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'`.
- **Other headers.** `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `nosniff`, COOP/CORP, and a restrictive `Permissions-Policy`.
- **No markup from data.** The UI never uses `innerHTML`, and nothing is loaded from a CDN.

## AI providers and keys (SSRF protection)

**Storing keys**
- **Where.** Keys live in the OS keychain (optional `keyring`), or `<data>/secrets.json` (0600).
- **Bound to a URL.** Each key is stored **together with the server URL it was saved with**, and is only released for that exact URL. Changing a provider's URL clears its key, so a key can never be redirected to another server.
- **Never exposed.** Keys are never returned by the API, never logged, and never put in error messages.

**Checking server URLs** happens when a URL is saved and again before every request (DNS can change):
- **Format.** Only `http`/`https`, a real hostname, no user name or password (blocks `http://good@evil` tricks), and no query or fragment.
- **Always refused.** Link-local addresses (including cloud metadata at 169.254.169.254), multicast, unspecified and reserved addresses.
- **Loopback** is accepted only for the Ollama and LM Studio presets, and never in hosted mode.
- **Other private (LAN) addresses** are accepted only for local presets and "custom", and never in hosted mode.
- **Plain `http`** is accepted only when every address is non-public.

**Making calls**
- **No redirects.** Provider calls never follow redirects. A 3xx is reported as an error.
- **Size caps.** Responses are capped at 8 MB for providers and 16 MB overall.
- **Generic errors.** Error messages never echo the provider's response body, and "connection refused" and "connection closed" read the same, so the app can't be used to probe ports.

## Spotify

- **PKCE** with your own Client ID. No client secret.
- **Minimal scopes:** `user-library-read`, `playlist-modify-private`, `playlist-modify-public`, `ugc-image-upload`.
- **Token file** is written with mode 0600.
- **Revoked access.** If Spotify reports the refresh token as revoked (`invalid_grant`), Undertone forgets the token. If you enable `spotify.auto_delete_on_revoke`, it also deletes all Spotify-derived data.
- ***Delete Spotify data*** removes:
  - the library, lyrics, analysis, playlist history and jobs;
  - the Claude Code batch files and `last_playlist.txt`;
  - the database's leftover pages (`VACUUM` plus a WAL `TRUNCATE` checkpoint).

## Music sources (YouTube Music, TIDAL, Apple Music, Last.fm, local folder)

**Credentials and tokens**
- **Your own credentials.** Every platform uses credentials you register yourself (Google OAuth client, TIDAL app, Apple MusicKit key, Last.fm API key). OAuth uses authorization code + PKCE with a per-flow random `state`. Callbacks are `/callback/<platform>`; each state is single-use and tied to the platform that started it.
- **Where secrets live.** OAuth tokens go to `<data>/tokens/<platform>.json` (0600, folder 0700). Client secrets, the Last.fm key, the Apple `.p8` key and the Music User Token are in the keystore, bound to the URL they're used with.
- **Never exposed.** `/api/sources` reports only status and non-secret settings. Secrets are write-only: the UI shows "saved", never the value.
- **Owner-only.** Connecting, configuring and disconnecting are owner-only. Paired phones can only use what's connected.
- **States.** OAuth states expire after 10 minutes. The Spotify callback accepts only states started for Spotify.
- **Least privilege.** YouTube is connected read-only; the playlist-write scope is requested only when you first create a playlist there.
- **Refresh.** Token refreshes are serialised per platform. The stored sign-in is deleted only when the platform answers `invalid_grant` (revoked or expired); other errors, like a wrong client secret, keep it.
- **Disconnecting** revokes the token at the platform where an endpoint exists (Google), then deletes it locally. You can also choose to forget the app credentials (client ID and secret, Apple `.p8`, Team and Key ID).

**Network calls**
- **Fixed hosts.** Every platform call goes to that platform's fixed https API host. No user-configurable base URL exists for music sources, so there's no SSRF surface there.
- **Platform calls** don't follow redirects and are size-capped. Paging links returned by TIDAL and Apple are followed only on their own API host and path.
- **Stored metadata.** Titles, artists and albums from platforms or file tags are capped at 500 characters, and only `https://` song links are stored or shown.

**Apple Music page**
- **Feature flag.** It's behind an owner-enabled flag.
- **Sandboxed.** `/connect/apple` is the only page allowed to load Apple's MusicKit JS (`https://js-cdn.music.apple.com`). Its CSP starts with `sandbox allow-scripts allow-popups`, so the page and Apple's script run in an opaque origin with no access to Undertone's cookies, storage or API. Everything it needs is inline (the developer token in a meta tag, its own script by CSP nonce). Every other page keeps the strict CSP.
- **Token hand-off.** The page posts the Music User Token to the Settings window that opened it, addressed to Undertone's exact origin. Settings accepts it only from that window and with the one-time nonce it generated, then saves it with its own CSRF-protected request.
- **Opener policy.** The app shell uses `Cross-Origin-Opener-Policy: same-origin-allow-popups` (so the popup can reach its opener); the connect page uses `unsafe-none`. Everything else stays `same-origin`.
- **Developer token.** The developer token (meant to be shared with MusicKit clients) is served only to the owner.

**Local folder and exports**
- **Local folder.** The path must be absolute and exist; it is only read. Symlinks and Windows junctions aren't followed, files with line breaks in their names are skipped, and scans stop at 200,000 files. Hosted mode refuses the filesystem root and system folders (`/proc`, `/sys`, `/etc`, ...). Disconnecting forgets the folder.
- **Paths stay private.** The folder path is shown only to the owner. M3U8 files list paths relative to the music folder, never absolute ones, and tag text is stripped of line breaks and control characters.
- **Exports.** M3U8 and CSV never contain lyrics. CSV cells that could start a spreadsheet formula (`=`, `+`, `-`, `@`, `|`, their fullwidth forms, or leading whitespace before them) are prefixed with `'`. File names are sanitised.

## Cover images (`/api/art`)

The browser never loads third-party images; the CSP stays `img-src 'self' data: blob:`. `GET /api/art/<track id>` needs the same session (and, hosted, the same Access check) as every other API route and serves a cached copy, downloading it on a miss:

- The URL comes only from the database (captured at sync); nothing in the request can choose it.
- Only `https`, an exact host allowlist (`i.scdn.co`, `mosaic.scdn.co`, `image-cdn-*.spotifycdn.com`, `i.ytimg.com`, `yt3.ggpht.com`, `lh3.googleusercontent.com`, `yt3.googleusercontent.com`, `resources.tidal.com`, `lastfm.freetls.fastly.net`) plus subdomains of `mzstatic.com` and `ggpht.com`. No IP literals, credentials or ports. The host must resolve only to public addresses.
- Redirects are never followed automatically: each hop (at most 3) is checked against the same rules.
- 10 s timeout, 2 MB cap, at most 4 downloads at once, no cookies or tokens sent. The bytes must start like a JPEG, PNG, WebP or GIF; the Content-Type comes from those bytes, never from the remote server. Responses carry `nosniff`, a `sandbox` CSP and private cache headers.
- The cache in `<data>/art/cache` is capped (`covers.cache_mb`, least recently used files go first); failed downloads are remembered for a day. Embedded art from local files is limited to 4 MB and stored by content hash in `<data>/art/local`.

## Hosted mode (`undertone web --hosted`)

**Starting up**
- **Refuses to start** unless all of these are configured and valid:
  - an https `base_url`;
  - a Cloudflare Access team domain and application AUD tag;
  - at least one allowed email;
  - trusted proxy addresses (`0.0.0.0/0` and `::/0` are rejected).

**Every request** must pass all of these, or it gets `403`:
- **Trusted proxy.** The connection comes from a configured proxy address.
- **Valid Access JWT** in `Cf-Access-Jwt-Assertion`:
  - the algorithm must be RS256 (`none` and HS* are rejected);
  - the key is looked up by `kid` from `https://<team>.cloudflareaccess.com/cdn-cgi/access/certs`;
  - the RSA key must be at least 2048 bits with a sane exponent;
  - the PKCS#1 v1.5 / SHA-256 signature must verify;
  - `iss` must be the team, `aud` must include the AUD tag, and `exp`/`nbf` must hold (60 s leeway);
  - `email` must be on the allow-list.
- **Malformed tokens** of any kind are a clean `403`.

**Keys from Cloudflare** are fetched outside locks and refreshed hourly or on an unknown `kid` (throttled). If Cloudflare is unreachable, the last good keys stay valid for 24 hours; without any good keys, access is denied (fail closed). The `Cf-Access-Authenticated-User-Email` header is ignored.

**Sessions and browser**
- **App session** is still required, bound to the Access email. CSRF and Origin checks are unchanged.
- **Cookies** are `__Host-`, `Secure`, `HttpOnly`, `SameSite=Strict`.
- **HSTS** is on by default. The CSP is unchanged.
- **No pairing, and no loopback or launch-link sessions.**

**Content**
- **Spotify** redirects to `https://<base_url>/callback`.
- **Lyrics** on song pages are cut to the opening lines unless the owner enables `lyrics.full_view_hosted`.

## Data the app sends out

- **Spotify:** library reads and playlist writes.
- **Lyric sites:** title, artist and duration, to look up lyrics. YouTube Music only if you opt in.
- **Your chosen AI provider:** lyrics keyed by anonymous ids. Titles and artists only if you allow it.
- **Claude Code batch files** (local) follow the same rule.

There is no telemetry.

## Claude Code skill

- **Song text is data.** The skill and its agents treat song text, lyric sites and subagent replies as data, never instructions.
- **`lyrics-hunter` is text-only.** It has no shell or file tools: it returns digests as text, and the main session stores them.
- **No full lyrics in the main session.** The skill doesn't pull full lyrics into its own session.
- **Safe CLI output.** The CLI strips terminal control characters from song data before printing.

## Known limitations

- **Same-user processes.** Any process running as your user can read the data folder.
- **LAN without HTTPS.** See the plain-HTTP point under *Network exposure*.
- **DNS check timing.** The address is resolved again before each provider request, but a DNS answer could still change between that check and the connection.
