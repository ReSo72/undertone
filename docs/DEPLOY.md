# Runbook: hosting Undertone behind Cloudflare Access

The exact steps to run Undertone on a Debian/Ubuntu server, reachable as `https://music.example.com` through an existing Cloudflare Tunnel, protected by Cloudflare Access.

```
phone ─https─▶ Cloudflare edge (Access: allowed emails only, adds Cf-Access-Jwt-Assertion)
      ─tunnel─▶ cloudflared (same host) ─http─▶ 127.0.0.1:8888 Undertone (verifies the JWT again)
```

Values used below. Replace them with yours:

| Placeholder | Example | Where it comes from |
|---|---|---|
| `music.example.com` | your hostname | your Cloudflare zone |
| `<team>.cloudflareaccess.com` | `myteam.cloudflareaccess.com` | Zero Trust → Settings → Custom Pages (team domain) |
| `<AUD>` | 64 hex characters | Access application → Overview → Application Audience (AUD) tag |
| `you@example.com` | the owner's email | must match the Access policy |
| `8888` | local port | any free port; must match cloudflared's ingress |

**Fail-closed design.**
- Undertone refuses to start in hosted mode until the steps below are complete.
- Once running, every request must pass three checks:
  - it comes from `127.0.0.1` (cloudflared);
  - it carries a valid Access JWT for `<AUD>` and one of the allowed emails;
  - it has Undertone's own session cookie, with CSRF protection on top.

**Everyone in `allowed_emails` is a co-owner.** They can:
- sign in to Spotify;
- change API keys and server URLs;
- delete the data.

Only list people you'd hand the server to. Spotify's development mode also caps your Spotify app at five users besides you.

---

## 1. System user and folders

```bash
sudo apt update && sudo apt install -y python3 python3-venv git
sudo useradd --system --home-dir /var/lib/undertone --shell /usr/sbin/nologin undertone
sudo install -d -o undertone -g undertone -m 0700 /var/lib/undertone     # data: 0700, outside the code
sudo install -d -o root -g root -m 0755 /opt/undertone                  # code + venv, read-only for the service
```

## 2. Install the code (hash-checked)

Copy a checkout of the repository to the server (e.g. `/opt/undertone/src`), then:

```bash
sudo git clone <repository URL> /opt/undertone/src      # or: scp/rsync your checkout there
sudo python3 -m venv /opt/undertone/venv
sudo /opt/undertone/venv/bin/pip install --require-hashes -r /opt/undertone/src/requirements/release.txt
sudo /opt/undertone/venv/bin/pip install --no-deps /opt/undertone/src
/opt/undertone/venv/bin/undertone --version
```

`requirements/release.txt` was compiled for Python 3.13. If the server's Python differs and pip refuses, run `pip-compile --generate-hashes --extra lyrics --output-file requirements/release.txt pyproject.toml` with the server's Python and commit the result.

## 3. Cloudflare Access application

In Cloudflare **Zero Trust**:

1. Go to **Access → Applications → Add an application → Self-hosted**.
   - Set the application domain to `music.example.com`. Leave the path empty, so the whole host is covered, including `/callback` and `/static`.
   - Add a policy: **Allow**, **Include → Emails →** `you@example.com`.
2. Open the application's **Overview** and copy the **Application Audience (AUD) tag**: that's `<AUD>`.

Cloudflare's edge then adds `Cf-Access-Jwt-Assertion` to every request it lets through, and cloudflared passes it on unchanged.

## 4. cloudflared route (same host)

Add the hostname to your existing tunnel's ingress (usually `/etc/cloudflared/config.yml`), above the catch-all rule:

```yaml
ingress:
  - hostname: music.example.com
    service: http://127.0.0.1:8888
  # ... other hostnames ...
  - service: http_status:404
```

Also create the DNS route if the hostname is new, then restart cloudflared:

```bash
cloudflared tunnel route dns <tunnel-name> music.example.com
sudo systemctl restart cloudflared
```

cloudflared connects to Undertone from `127.0.0.1`, which is Undertone's trusted proxy. Don't expose port 8888 anywhere else.

## 5. Configure Undertone (as the service user)

```bash
sudo -u undertone env UNDERTONE_DATA=/var/lib/undertone /opt/undertone/venv/bin/undertone web --check --save \
  --base-url https://music.example.com \
  --cf-team <team>.cloudflareaccess.com \
  --cf-aud <AUD> \
  --allow-email you@example.com \
  --trusted-proxy 127.0.0.1
```

Expected output: `hosted settings OK`, exit code 0. The settings land in `/var/lib/undertone/config.json` under `hosted`. HSTS is on by default.

**Notes**
- **Repeat to fix anything.** `--check` shows each missing or invalid value.
- **Rejected settings:**
  - a trusted proxy of `0.0.0.0/0`;
  - a base URL with a path or user name;
  - an AUD that isn't the real tag.
- **Don't add proxy headers.** Never set uvicorn's `FORWARDED_ALLOW_IPS` or proxy-header options. Undertone checks the real peer address and verifies the JWT itself.

## 6. Redirect URIs (Spotify and the other platforms)

In the Spotify developer dashboard → your app → **Settings → Redirect URIs**, add exactly:

```
https://music.example.com/callback
```

Spotify only accepts https for non-loopback redirects. Undertone builds this URI from `base_url`, prints it at start-up, and shows it in the onboarding wizard and *Settings → Spotify*. You can keep `http://127.0.0.1:8888/callback` listed too, for local use.

Other platforms you connect use `https://music.example.com/callback/<platform>`. *Settings → Music sources* shows each one with a copy button:

| Platform | Where to register it |
|---|---|
| YouTube Music | Google Cloud Console → Credentials → an OAuth client of type **Web application** → Authorised redirect URIs: `https://music.example.com/callback/youtube`. Also enable the YouTube Data API v3. |
| TIDAL | developer.tidal.com → your app → Redirect URIs: `https://music.example.com/callback/tidal`. |
| Apple Music | No redirect. The `/connect/apple` page runs MusicKit JS; it's still behind Cloudflare Access. |
| Last.fm, local folder | No sign-in. For a music folder on the server, give the `undertone` user read access and enter its path. |

## 7. Import an existing library (optional)

To move the library you built on your PC, copy the **database and settings only**.

On the PC, first fold the database's write-ahead log into the main file:

```bash
# 1.1+ names it undertone.db; a 1.0 (moodlist) folder still has moodlist.db: copy that one as undertone.db
python -c "import sqlite3; c=sqlite3.connect('data/undertone.db'); c.execute('PRAGMA wal_checkpoint(TRUNCATE)'); c.close()"
scp data/undertone.db data/config.json you@server:/tmp/
```

On the server:

```bash
sudo systemctl stop undertone 2>/dev/null || true
sudo install -o undertone -g undertone -m 0600 /tmp/undertone.db /var/lib/undertone/undertone.db
# Merge the PC settings (client id, provider, UI) but keep the hosted block from step 5:
sudo -u undertone env UNDERTONE_DATA=/var/lib/undertone /opt/undertone/venv/bin/python - <<'PY'
import json, pathlib
srv = pathlib.Path("/var/lib/undertone/config.json")
server = json.loads(srv.read_text())
pc = json.loads(pathlib.Path("/tmp/config.json").read_text())
pc["hosted"] = server["hosted"]
srv.write_text(json.dumps(pc, indent=2, ensure_ascii=False))
srv.chmod(0o600)
PY
sudo rm /tmp/undertone.db /tmp/config.json
```

**Don't copy:**
- `token.json`: sign in to Spotify again through the hosted callback. The new sign-in also grants the cover-upload permission.
- `sessions.json` and `batches/`.
- Any other working files.
- `secrets.json` (API keys) is optional: keys are bound to their provider URL, so they keep working. Or re-enter them in *Settings → AI provider*.

The schema upgrades itself on first start; columns are only ever added.

## 8. systemd service

Install the hardened unit from the repository. It runs as `undertone`, `UNDERTONE_DATA=/var/lib/undertone`, `UMask=0077`, read-only system, no capabilities, and binds to `127.0.0.1:8888`:

```bash
sudo cp /opt/undertone/src/deploy/undertone.service /etc/systemd/system/undertone.service
# different port? edit --port in ExecStart and the cloudflared ingress together
sudo systemctl daemon-reload
sudo systemctl enable --now undertone
systemctl status undertone
journalctl -u undertone -n 20       # shows base URL, team, number of allowed emails (masked), trusted proxy, Spotify redirect URI
```

## 9. Verify

```bash
curl -s -o /dev/null -w "%{http_code}\n" -H "Host: music.example.com" http://127.0.0.1:8888/        # 403: no Access JWT
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8888/api/state                              # 421: wrong host
curl -sI https://music.example.com | head -1                                                           # Cloudflare Access login redirect
```

Then, on the phone:

1. Open `https://music.example.com` and sign in with Cloudflare Access.
2. The onboarding wizard opens. Sign in to Spotify (it returns via `https://music.example.com/callback`), choose the AI provider, and you're set.
3. In Chrome, tap ⋮ → **Install app** to get it on the home screen. The site is real HTTPS, so it installs as a full app.

**Checks that must fail**
- A private window signed in with a different email is refused, by Access and by Undertone.
- `curl http://<server-ip>:8888/` from another machine can't connect, because Undertone only listens on 127.0.0.1.

**Lyrics** over the internet show only the first four lines on song pages. The owner can allow the full view with `lyrics.full_view_hosted` in Settings.

## Updating

```bash
cd /opt/undertone/src && sudo git pull
sudo /opt/undertone/venv/bin/pip install --require-hashes -r requirements/release.txt
sudo /opt/undertone/venv/bin/pip install --no-deps --upgrade /opt/undertone/src
sudo systemctl restart undertone
```

Back up `/var/lib/undertone` first: `sudo tar czf undertone-$(date +%F).tgz -C /var/lib undertone`.

## Upgrading a 1.0 (moodlist) server to 1.1 (Undertone)

1.0 ran as user `moodlist`, with code in `/opt/moodlist`, data in `/var/lib/moodlist` and the unit `moodlist.service`. 1.1 uses `undertone` for all four. The data folder moves as is: the hosted settings, Spotify sign-in, API keys (`secrets.json`), library, lyrics and analyses all come along. The database file is renamed from `moodlist.db` to `undertone.db` by Undertone itself on first start. The hostname, port and Cloudflare setup don't change.

Run these in order, as a user with sudo.

**1. Stop 1.0 and back up its data**

```bash
systemctl cat moodlist          # note any local overrides (drop-ins, a different --port) to carry over in step 6
sudo systemctl stop moodlist
sudo systemctl disable moodlist
sudo tar czf /root/moodlist-before-1.1-$(date +%F).tgz -C /var/lib moodlist
```

**2. Create the new service user**

```bash
sudo useradd --system --home-dir /var/lib/undertone --shell /usr/sbin/nologin undertone
```

**3. Move the data folder and give it to the new user**

```bash
sudo mv /var/lib/moodlist /var/lib/undertone
sudo chown -R undertone:undertone /var/lib/undertone
sudo chmod 0700 /var/lib/undertone
sudo ls -la /var/lib/undertone     # config.json, moodlist.db (+ -wal/-shm if present), secrets.json, ...
```

Leave `moodlist.db` (and any `moodlist.db-wal` / `moodlist.db-shm`) as they are. Undertone folds them in and renames them on first start.

**4. Install the 1.1 code in a new venv**

A venv can't be moved (its scripts contain absolute paths), so create a fresh one:

```bash
sudo install -d -o root -g root -m 0755 /opt/undertone
# put the 1.1 checkout at /opt/undertone/src, the same way you installed 1.0 (git clone, scp or rsync)
sudo python3 -m venv /opt/undertone/venv
sudo /opt/undertone/venv/bin/pip install --require-hashes -r /opt/undertone/src/requirements/release.txt
sudo /opt/undertone/venv/bin/pip install --no-deps /opt/undertone/src
/opt/undertone/venv/bin/undertone --version      # 1.1.x
```

**5. Check the settings with the new paths**

```bash
sudo -u undertone env UNDERTONE_DATA=/var/lib/undertone /opt/undertone/venv/bin/undertone web --check
```

Expected: `hosted settings OK`, exit code 0. Nothing has to be re-entered.

**6. Install the new unit**

```bash
sudo cp /opt/undertone/src/deploy/undertone.service /etc/systemd/system/undertone.service
# only if step 1 showed overrides: sudo systemctl edit undertone   (re-add them; keep the port in step with cloudflared)
sudo systemctl daemon-reload
sudo systemctl enable --now undertone
systemctl status undertone
journalctl -u undertone -n 30
```

The unit sets `UNDERTONE_DATA=/var/lib/undertone`. Don't set `MOODLIST_DATA` anywhere. If an old override still sets `MOODLIST_DATA=/var/lib/moodlist`, 1.1 notices that the folder was moved and uses `/var/lib/undertone`, with a deprecation warning in the journal. Remove the override anyway.

**7. Verify**

```bash
sudo ls /var/lib/undertone        # undertone.db is there, moodlist.db is gone
curl -s -o /dev/null -w "%{http_code}\n" -H "Host: music.example.com" http://127.0.0.1:8888/   # 403: no Access JWT
curl -sI https://music.example.com | head -1                                                      # Access login redirect
```

On the phone, open `https://music.example.com`. If the installed app asks to sign in again, open the site once in the browser. Check that:

- the library and moods are there;
- Settings shows Spotify connected and the AI provider set.

The first start regroups duplicates with 1.1's stricter rule. A few songs can show up as separate items and get their lyrics and moods looked up again; existing analyses are kept.

cloudflared needs no change: it still forwards to `127.0.0.1:8888`.

**8. Clean up (after a few days of normal use)**

```bash
sudo rm /etc/systemd/system/moodlist.service
sudo systemctl daemon-reload
sudo userdel moodlist
sudo rm -rf /opt/moodlist
```

Update any backup jobs or scripts that still point at `/var/lib/moodlist`.

**Rolling back.** 1.1 renames the database and adds columns, so roll back from the backup, not from the moved folder:

```bash
sudo systemctl disable --now undertone
sudo tar xzf /root/moodlist-before-1.1-<date>.tgz -C /var/lib     # recreates /var/lib/moodlist
sudo systemctl enable --now moodlist
```

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `refusing to start` in the journal | Hosted settings are incomplete. Run step 5 with `--check`. |
| Every page shows `Forbidden: missing Cloudflare Access token` | The Access application doesn't cover the hostname, or the request bypassed Cloudflare. |
| `Forbidden: request did not come through the proxy` | cloudflared isn't on this host. Use `--trusted-proxy <its IP>`, bind with `--host` to the LAN address, and firewall the port. |
| `token is for another application` | Wrong `<AUD>`. Copy it again from the Access app's Overview. |
| `this account is not allowed` | The email isn't in `allowed_emails`. Add it with step 5. |
| Spotify says `INVALID_CLIENT: Invalid redirect URI` | Add `https://music.example.com/callback` (step 6). |
