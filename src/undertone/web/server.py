"""``undertone web``: run the app with uvicorn."""
from __future__ import annotations

import socket
import sys
import threading
import webbrowser

from undertone import config


def lan_ip() -> str | None:
    """Best guess at this machine's LAN address (no packets are sent)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        return None if ip.startswith("127.") else ip
    except OSError:
        return None
    finally:
        s.close()


def serve_hosted(cfg: dict, host: str | None = None, port: int = config.REDIRECT_PORT):
    """Hosted mode: plain HTTP on 127.0.0.1 (or a LAN address) for a TLS proxy such as cloudflared,
    with Cloudflare Access verified on every request. Refuses to start when misconfigured."""
    import uvicorn

    from undertone.web import hosted as hosted_mode
    from undertone.web.app import create_app

    cfg = hosted_mode.merged(cfg)
    problems = hosted_mode.validate(cfg)
    if problems:
        print("error: hosted mode is not configured, refusing to start:", file=sys.stderr)
        for p in problems:
            print(f"  - {p}", file=sys.stderr)
        print("Set them with: undertone web --hosted --save --base-url ... --cf-team ... --cf-aud ... --allow-email ...", file=sys.stderr)
        print("See docs/DEPLOY.md.", file=sys.stderr)
        sys.exit(2)
    config.ensure_data_dir()
    bind = host or "127.0.0.1"
    app = create_app(hosted=cfg, port=port)
    print(f"Undertone (hosted) listening on http://{bind}:{port} for {cfg['base_url']}")
    print(f"Cloudflare Access: {cfg['cf_team']} · {hosted_mode.describe_emails(cfg['allowed_emails'])}")
    print(f"Trusted proxy addresses: {', '.join(map(str, cfg['trusted_proxies']))}")
    print(f"Spotify Redirect URI to add in your app's dashboard: {cfg['base_url']}/callback")
    uvicorn.run(app, host=bind, port=port, log_level="warning", access_log=False, server_header=False,
                proxy_headers=False)


def serve(host: str | None = None, port: int = config.REDIRECT_PORT, lan: bool = False, open_browser: bool = True,
          certfile: str | None = None, keyfile: str | None = None, allow_hosts: list[str] | None = None):
    import uvicorn

    from undertone.web.app import create_app

    config.ensure_data_dir()
    https = bool(certfile and keyfile)
    scheme = "https" if https else "http"
    allowed = {f"127.0.0.1:{port}", f"localhost:{port}"}
    lan_url = None
    if lan:
        ip = lan_ip()
        if not ip:
            print("error: could not find a LAN address; connect to Wi-Fi or pass --host", file=sys.stderr)
            sys.exit(1)
        bind = host or "0.0.0.0"
        allowed.add(f"{ip}:{port}")
        if host and host not in ("0.0.0.0", "::"):
            allowed.add(f"{host}:{port}")
        lan_url = f"{scheme}://{ip}:{port}"
    else:
        bind = host or "127.0.0.1"
        if bind not in ("127.0.0.1", "localhost", "::1"):
            print("error: without --lan Undertone only listens on 127.0.0.1. Use --lan to reach it from your phone "
                  "(a pairing code is then required).", file=sys.stderr)
            sys.exit(1)
    for extra in allow_hosts or []:  # e.g. a tailscale serve name; such visitors must always pair
        extra = extra.strip().lower()
        if extra:
            allowed.add(extra if ":" in extra else extra)
            allowed.add(f"{extra}:{port}")
            lan_url = lan_url or f"https://{extra}"
    pairing = lan or bool(allow_hosts)
    import os
    import secrets
    # Jupyter-style launch link: the desktop browser only gets a session by opening this URL.
    launch_token = (os.environ.get("UNDERTONE_LAUNCH_TOKEN") or os.environ.get("MOODLIST_LAUNCH_TOKEN")
                    or secrets.token_urlsafe(24))
    app = create_app(lan=pairing, allowed_hosts=allowed, https=https, lan_url=lan_url, port=port,
                     launch_token=launch_token)
    local_url = f"{scheme}://127.0.0.1:{port}/"
    launch_url = f"{local_url}?token={launch_token}"
    print(f"Undertone is running. Open this link on this computer (it signs this browser in):\n  {launch_url}")
    if pairing:
        code = app.state.security.current_code()
        print(f"\nPhone: open {lan_url} on the same Wi-Fi and enter the pairing code  {code[:4]} {code[4:]}")
        print("(codes work once and expire after 5 minutes; get a fresh one in Settings > Phone on this computer)")
        print("or scan this QR code (also shown in Settings > Phone on this computer):\n")
        try:
            import segno
            segno.make(f"{lan_url}/#/pair/{code}", error="m").terminal(compact=True)
        except Exception:
            pass
        if not https:
            print("Note: over plain http the phone gets the full app in the browser, but Android only installs it "
                  "as a standalone PWA from a secure origin. See README > Phone for HTTPS options.\n")
    print("Press Ctrl+C to stop.")
    if open_browser:
        threading.Timer(1.0, lambda: webbrowser.open(launch_url)).start()
    # proxy_headers=False: never let X-Forwarded-For/Host make a remote request look local.
    uvicorn.run(app, host=bind, port=port, log_level="warning", access_log=False,
                ssl_certfile=certfile, ssl_keyfile=keyfile, server_header=False, proxy_headers=False)
