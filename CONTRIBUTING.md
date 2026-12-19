# Contributing

Thanks for helping. Undertone is a small, local-first project; keep changes focused and easy to review.

## Setup

```bash
python -m venv .venv
.venv/bin/pip install -e ".[all,dev]"          # Windows: .venv\Scripts\pip
python -m playwright install chromium          # optional, for the browser smoke test
pytest
```

Develop the UI against the synthetic demo library, never your own:

```bash
python scripts/make_demo_data.py demo-data
UNDERTONE_DATA=demo-data undertone web --port 8899
```

## Ground rules

- **Never commit personal data.** That means `data/`, tokens, keys, your library, or lyrics. `.gitignore` covers the usual paths; check `git status` before every commit. Screenshots must come from the demo library.
- **No lyrics redistribution.** Don't add features that publish, share or bulk-export lyrics. Lyrics are cached only for the user's own analysis.
- **Respect Spotify's terms.** Keep Spotify data out of AI prompts by default (`analysis.send_metadata` stays opt-in). Don't ship Spotify logo files. Link back to Spotify with its wording ("OPEN SPOTIFY"). Read the README section on Spotify's rules before touching sync, playlists or analysis.
- **Keep the core light.** `config`, `storage`, `spotify`, `lyrics`, `analysis` and `providers` use only the standard library. Web-only dependencies stay under `undertone/web`.
- **No front-end build step.** The UI is plain ES modules and CSS served as-is: no CDN, and no inline scripts or styles (the CSP forbids them). Build DOM with the `h()` helper from `dom.js`; never use `innerHTML`.
- **Two languages.** Every UI string lives in both `i18n-en.js` and `i18n-ar.js`. The browser smoke test fails on missing keys. Use logical CSS properties (`inline-start`, `margin-inline`) so RTL keeps working.
- **Accessibility.**
  - Every control has a label and works with the keyboard.
  - Text contrast is at least 4.5:1 in both themes.
  - Touch targets are 44 px or larger.
  - Layouts work from 360 px up.

## Adding an AI provider

Most providers speak the OpenAI chat-completions protocol: add a `ProviderSpec` to `SPECS` in `src/undertone/providers/__init__.py` with its base URL. For a new protocol:

1. Subclass `Provider` in `providers/adapters.py` and implement `_complete()`, which returns a `Completion`.
2. Map HTTP failures with `status_error()` so retries and messages stay consistent.
3. Never put the key in a URL, a log line or an exception message.
4. Add mocked-HTTP tests in `tests/test_providers.py`, using the `http` fixture.

## Adding a music source

1. Create `src/undertone/sources/<name>.py` with a `SourceSpec` (what it supports) and a `MusicSource` subclass.
   - OAuth platforms subclass `OAuthSource` and set `AUTH_URL`, `TOKEN_URL` and `SCOPES`.
   - Implement `sync()` with `storage.upsert_source_track()`, and optionally `find()` and `create_playlist()`.
2. Register it in `sources/__init__.py`, and add its settings fields in `web/app.py` (`source_put`, owner-only) and the Settings UI (`views/settings.js`).
3. **Security rules:**
   - Only call the platform's fixed https API host.
   - Never return tokens or secrets from the API.
   - Use `net.request(..., follow_redirects=False)`.
4. Add mocked-HTTP tests to `tests/test_sources.py`.
5. If a platform has no usable public API, add it to `UNSUPPORTED` with the reason instead.

## Tests

- **Coverage.** Unit tests cover the core; API tests use Starlette's `TestClient`; one headless Chromium smoke test drives the UI.
- **No real services.** HTTP is faked at `undertone.net.transport`. Tests must never call Spotify, lyric sites or AI providers.
- **Run `pytest`** before you open a pull request.

## Commits

Small, logical commits with plain, descriptive messages. Update `CHANGELOG.md` for user-visible changes.
