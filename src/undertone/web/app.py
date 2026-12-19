"""Starlette application: JSON API + static PWA shell."""
from __future__ import annotations

import base64
import binascii
import functools
import hashlib
import json
import math
import re
import secrets
import sys
import threading
import time
from pathlib import Path

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from undertone import (__version__, analysis, art, builder, catalog, config, jobs, keystore, lyrics, providers, sources,
                       spotify,
                      storage)
from undertone.analysis import MOODS
from undertone.providers import urlpolicy
from undertone.web import hosted as hosted_mode
from undertone.web.cfaccess import AccessDenied
from undertone.web.security import (CSRF_COOKIE, CSRF_HEADER, SECURITY_HEADERS, SESSION_COOKIE, Security,
                                   is_loopback)

STATIC = Path(__file__).parent / "static"


def _static_version() -> str:
    """Content hash of every static file: changes whenever any shipped asset changes."""
    import hashlib
    h = hashlib.sha256(__version__.encode())
    for f in sorted(p for p in STATIC.rglob("*") if p.is_file()):
        h.update(str(f.relative_to(STATIC)).encode())
        h.update(f.read_bytes())
    return h.hexdigest()[:12]


class VersionedStatic(StaticFiles):
    """/static: long-lived caching only for URLs carrying the current ?v= build hash;
    anything else revalidates with ETag every time."""

    def __init__(self, *a, version: str, **kw):
        super().__init__(*a, **kw)
        self.version = version

    def file_response(self, full_path, stat_result, scope, status_code=200):
        resp = super().file_response(full_path, stat_result, scope, status_code)
        qs = scope.get("query_string", b"").decode()
        resp.headers["Cache-Control"] = ("public, max-age=31536000, immutable" if f"v={self.version}" in qs
                                         else "no-cache")
        return resp


class PathVersionedStatic(StaticFiles):
    """/static/v/<build hash>/...: the page loads its files here, so ES module imports (which can't carry a
    ?v= query) get the build hash in their path too. A proxy that overrides cache headers (e.g. a CDN's
    browser-cache TTL) then can't serve old code after an update: every build has new addresses.
    An older hash still gets today's file, uncached, so a page left open keeps working until reloaded."""

    def __init__(self, *a, version: str, **kw):
        super().__init__(*a, **kw)
        self.version = version

    def get_path(self, scope):
        import os
        from starlette._utils import get_route_path
        ver, _, rest = get_route_path(scope).lstrip("/").partition("/")
        scope["undertone_build"] = ver
        return os.path.normpath(os.path.join(*rest.split("/"))) if rest else ""

    def file_response(self, full_path, stat_result, scope, status_code=200):
        resp = super().file_response(full_path, stat_result, scope, status_code)
        resp.headers["Cache-Control"] = ("public, max-age=31536000, immutable" if scope.get("undertone_build") == self.version
                                         else "no-cache")
        return resp


MAX_BODY = 1_500_000
PUBLIC_API = {"/api/pair", "/api/session"}


class BodyTooLarge(Exception):
    pass


async def read_body(request: Request) -> bytes:
    """Read the request body, enforcing MAX_BODY while streaming (chunked uploads have no Content-Length)."""
    cl = request.headers.get("content-length")
    if cl and cl.isdigit() and int(cl) > MAX_BODY:
        raise BodyTooLarge()
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_BODY:
            raise BodyTooLarge()
        chunks.append(chunk)
    return b"".join(chunks)


def _no_constants(name):
    raise ValueError(f"{name} is not allowed")


def parse_json(raw: bytes) -> dict:
    """Strict JSON object: NaN/Infinity rejected."""
    body = json.loads(raw, parse_constant=_no_constants) if raw else {}
    if not isinstance(body, dict):
        raise ValueError("JSON body must be an object")
    return body


class ApiError(Exception):
    def __init__(self, status: int, message: str, code: str | None = None):
        super().__init__(message)
        self.status = status
        self.code = code


_DEFAULT_CODES = {400: "bad_request", 401: "auth", 403: "forbidden", 404: "not_found", 409: "conflict",
                  413: "too_large", 421: "bad_host", 429: "rate_limited", 500: "internal", 502: "upstream"}


def err(status, message, code=None):
    """Every error carries a stable machine code (the UI translates by code, never by message)."""
    return JSONResponse({"error": message, "code": code or _DEFAULT_CODES.get(status, "error")}, status_code=status)


# ------------------------------------------------------------------ middleware
class Guard:
    """Host check, auth, CSRF, security headers. Pure ASGI so it also covers static files."""

    def __init__(self, app, security: Security):
        self.app = app
        self.sec = security

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        req = Request(scope)
        host = req.headers.get("host")

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                existing = {k.decode().lower() for k, _ in headers}
                for k, v in SECURITY_HEADERS.items():
                    if k.lower() not in existing:
                        headers.append((k.encode(), v.encode()))
                if req.url.path.startswith("/api/") and not (
                        req.url.path.startswith("/api/art/") and "cache-control" in existing):
                    headers.append((b"cache-control", b"no-store"))  # cover images set their own (private)
                if self.sec.hosted and self.sec.hosted.get("hsts"):
                    headers.append((b"strict-transport-security", b"max-age=31536000"))
                message["headers"] = headers
            await send(message)

        if not self.sec.host_ok(host):
            if req.url.path.startswith("/api/"):
                return await err(421, "invalid Host header", "bad_host")(scope, receive, send_with_headers)
            return await PlainTextResponse("Invalid Host header", 421)(scope, receive, send_with_headers)
        path = req.url.path
        if self.sec.hosted:
            # Fail closed: only the trusted proxy may connect, and every request needs a valid Access JWT.
            peer = req.client.host if req.client else None
            if not hosted_mode.is_trusted(peer, self.sec.proxies):
                return await self._deny(scope, receive, send_with_headers, path, "request did not come through the proxy")
            try:
                claims = await run_in_threadpool(self.sec.access.verify, req.headers.get("cf-access-jwt-assertion"))
            except AccessDenied as e:
                return await self._deny(scope, receive, send_with_headers, path, str(e))
            scope.setdefault("state", {})["access_email"] = str(claims.get("email", "")).lower()
        if path.startswith("/api/"):
            cl = req.headers.get("content-length")
            if cl and cl.isdigit() and int(cl) > MAX_BODY:
                return await err(413, "request too large", "too_large")(scope, receive, send_with_headers)
            token = req.cookies.get(self.sec.session_cookie)
            unsafe = req.method not in ("GET", "HEAD", "OPTIONS")
            if unsafe and not self.sec.origin_ok(req.headers.get("origin"), host):
                return await err(403, "cross-origin request blocked", "origin")(scope, receive, send_with_headers)
            if path not in PUBLIC_API:
                sess = self.sec.session(token)
                if not sess:
                    return await err(401, "not paired", "auth")(scope, receive, send_with_headers)
                if self.sec.hosted and sess.get("email") != scope["state"].get("access_email"):
                    return await err(401, "session belongs to another account", "auth")(scope, receive, send_with_headers)
                if unsafe and not self.sec.check_csrf(token, req.cookies.get(CSRF_COOKIE),
                                                      req.headers.get(CSRF_HEADER)):
                    return await err(403, "missing or invalid CSRF token", "csrf")(scope, receive, send_with_headers)
        return await self.app(scope, receive, send_with_headers)

    @staticmethod
    async def _deny(scope, receive, send, path, reason):
        if path.startswith("/api/"):
            return await err(403, f"Cloudflare Access check failed: {reason}", "access")(scope, receive, send)
        return await PlainTextResponse(f"Forbidden: {reason}", 403)(scope, receive, send)


def api(fn):
    """Wrap a blocking handler ``fn(req, body) -> dict`` as an async JSON endpoint."""
    @functools.wraps(fn)
    async def endpoint(request: Request):
        body = {}
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            try:
                body = parse_json(await read_body(request))
            except BodyTooLarge:
                return err(413, "request too large", "too_large")
            except (ValueError, UnicodeDecodeError) as e:
                return err(400, f"invalid JSON body: {e}" if "not allowed" in str(e) else "invalid JSON body", "bad_json")
        try:
            out = await run_in_threadpool(fn, request, body)
        except ApiError as e:
            return err(e.status, str(e), e.code)
        except spotify.NotLoggedIn as e:
            return err(409, str(e), "spotify_auth")
        except spotify.SpotifyError as e:
            return err(502, str(e), "spotify")
        except providers.ProviderError as e:
            return err(502, str(e), "provider")
        except sources.SourceError as e:
            status = (400 if e.code in ("bad_key", "bad_value", "not_configured", "missing_dependency", "not_found")
                      else 409 if e.code in ("not_connected", "quota", "no_channel", "disabled", "auth_failed")
                      else 502)
            return err(status, str(e), e.code if e.code != "source" else "upstream")
        except (ValueError, KeyError, TypeError) as e:
            return err(400, str(e) or type(e).__name__, "bad_request")
        except Exception:  # never leak a traceback to the client
            import logging
            logging.getLogger("undertone").exception("unexpected error in %s", request.url.path)
            return err(500, "unexpected error; see the Undertone terminal or log", "internal")
        if isinstance(out, Response):
            return out
        return JSONResponse(out)
    return endpoint


def _int(v, default=None, lo=None, hi=None):
    try:
        x = int(v)
    except (TypeError, ValueError):
        return default
    if lo is not None:
        x = max(lo, x)
    if hi is not None:
        x = min(hi, x)
    return x


# Spotify ids are bare; other platforms are "<source>:<id>" (e.g. youtube:dQw4w9WgXcQ, apple:i.AbC123).
_TRACK_ID = re.compile(r"^[A-Za-z0-9]{1,64}(?::[A-Za-z0-9_-]{1,100}(?:\.[A-Za-z0-9_-]{1,100})*)?$")


def _spec(pid: str):
    try:
        return providers.spec(pid)
    except providers.ProviderError:
        raise ApiError(404, f"unknown provider '{pid[:40]}'", "not_found")


_SYSTEM_DIRS = {"/", "/proc", "/sys", "/etc", "/dev", "/boot", "/root", "/run", "/var", "/usr", "/bin", "/sbin",
                "/lib", "/lib64", "/opt", "/srv", "/tmp"}


def _system_folder(p: Path) -> bool:
    """Hosted mode: refuse the filesystem root and system folders as a 'music folder'."""
    posix = p.as_posix().rstrip("/") or "/"
    if p.parent == p or posix in _SYSTEM_DIRS:
        return True
    return any(posix.startswith(d + "/") for d in ("/proc", "/sys", "/etc", "/dev", "/boot", "/root", "/run"))


def _tid(request) -> str:
    tid = request.path_params["tid"]
    if not _TRACK_ID.match(tid):
        raise ApiError(400, "bad track id")
    return tid


# ------------------------------------------------------------------- factory
def create_app(lan: bool = False, allowed_hosts: set[str] | None = None, https: bool = False,
               lan_url: str | None = None, port: int = config.REDIRECT_PORT, hosted: dict | None = None,
               access=None, launch_token: str | None = None) -> Starlette:
    """``lan``: other devices may pair. ``allowed_hosts``: Host headers accepted (others get 421).
    ``hosted``: hosted-mode settings (behind a TLS proxy + Cloudflare Access); refuses invalid config."""
    if hosted is not None:
        hosted = hosted_mode.merged(hosted)
        problems = hosted_mode.validate(hosted)
        if problems:
            raise ValueError("hosted mode is not configured: " + "; ".join(problems))
        access = access or hosted_mode.build_access(hosted)
        allowed_hosts = {hosted_mode.host_header(hosted)}
        lan = False
    allowed_hosts = allowed_hosts or {f"127.0.0.1:{port}", f"localhost:{port}"}
    sec = Security(lan=lan, allowed_hosts=allowed_hosts, https=https, hosted=hosted, access=access,
                   launch_token=launch_token)
    urlpolicy.hosted_mode = bool(hosted)
    COOKIE = sec.session_cookie
    # Spotify must redirect back to this very server: derived from the public base URL or the real port.
    redirect_uri = f"{hosted['base_url']}/callback" if hosted else f"http://127.0.0.1:{port}/callback"
    public_base = hosted["base_url"] if hosted else f"http://127.0.0.1:{port}"

    def redirect_for(sid: str) -> str:
        """OAuth redirect URI for a music source on this server (Spotify keeps /callback)."""
        return redirect_uri if sid == "spotify" else f"{public_base}/callback/{sid}"
    static_version = _static_version()
    index_template = re.sub(r'((?:href|src)=")/static/([^"?]+)"', rf'\1/static/v/{static_version}/\2"',
                            (STATIC / "index.html").read_text(encoding="utf-8"))
    mgr = jobs.JobManager()
    oauth_pending: dict[str, dict] = {}
    oauth_lock = threading.Lock()
    STATE_TTL = 600  # OAuth sign-in links expire after 10 minutes

    def remember_state(st: str, verifier: str, source: str):
        with oauth_lock:
            now = time.time()
            for k in [k for k, v in oauth_pending.items() if now - v["t"] > STATE_TTL]:
                oauth_pending.pop(k, None)
            oauth_pending[st] = {"verifier": verifier, "t": now, "source": source}

    def take_state(st: str, source: str) -> dict | None:
        """Single-use, unexpired, and started by the same platform."""
        with oauth_lock:
            pending = oauth_pending.pop(st, None)
        if not pending or pending.get("source") != source or time.time() - pending["t"] > STATE_TTL:
            return None
        return pending

    def con():
        return storage.connect()

    loopback_hosts = {f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"}

    def on_loopback(request) -> bool:
        """A loopback peer that also addressed a loopback host. (A reverse proxy on this machine forwards
        remote users from 127.0.0.1, but with its own Host; uvicorn runs with proxy_headers=False.)"""
        host = (request.headers.get("host") or "").lower()
        return not sec.hosted and is_loopback(request.client.host if request.client else None) and host in loopback_hosts

    def is_local(request) -> bool:
        """The desktop: a session created with the launch token, used from loopback."""
        s = sec.session(request.cookies.get(COOKIE))
        return bool(s and s["kind"] == "local" and on_loopback(request))

    def is_owner(request) -> bool:
        """May use owner-only actions (Spotify sign-in, batch export): the desktop browser locally,
        or the Cloudflare Access-verified owner in hosted mode."""
        return is_local(request) or bool(sec.hosted and request.scope.get("state", {}).get("access_email"))

    def require_owner(request):
        if not is_owner(request):
            raise ApiError(403, "only the owner can change this (on the computer running Undertone)", "owner_only")

    def set_session_cookies(resp, token, csrf):
        resp.set_cookie(COOKIE, token, **sec.cookie_kwargs())
        resp.set_cookie(CSRF_COOKIE, csrf, **dict(sec.cookie_kwargs(), httponly=False))

    # ---------------------------------------------------------- shell / auth
    async def index(request: Request):
        launch = request.query_params.get("token")
        if launch is not None:
            # Jupyter-style launch link opened by `undertone web`: trade it for a session, then drop it from the URL.
            resp = RedirectResponse("/", status_code=303, headers={"Cache-Control": "no-store"})
            if on_loopback(request) and sec.check_launch_token(launch):
                token, csrf = sec.create_session("local", request.client.host)
                set_session_cookies(resp, token, csrf)
            return resp
        # same-origin-allow-popups: the Apple Music connect popup can postMessage its token back (API: same-origin)
        resp = HTMLResponse(index_template, headers={"Cache-Control": "no-cache",
                                                     "Cross-Origin-Opener-Policy": "same-origin-allow-popups"})
        if sec.hosted:
            email = request.scope.get("state", {}).get("access_email")
            current = sec.session(request.cookies.get(COOKIE))
            if email and (not current or current.get("email") != email):
                token, csrf = sec.create_session("hosted", request.client.host, email=email)
                set_session_cookies(resp, token, csrf)
        return resp

    async def sw(request):
        return FileResponse(STATIC / "sw.js", media_type="text/javascript",
                            headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})

    async def manifest(request):
        return FileResponse(STATIC / "manifest.webmanifest", media_type="application/manifest+json")

    @api
    def session_info(request, body):
        s = sec.session(request.cookies.get(COOKIE))
        return {"authenticated": bool(s), "lan": sec.lan, "local": is_owner(request),
                "kind": s["kind"] if s else None, "hosted": bool(sec.hosted)}

    async def pair(request: Request):
        ip = request.client.host if request.client else "?"
        if not sec.lan:
            return err(404, "pairing is only used in LAN mode", "not_lan")
        if sec.rate_limited(ip):
            return err(429, "too many attempts; wait 10 minutes", "rate_limited")
        try:
            body = parse_json(await read_body(request))
        except BodyTooLarge:
            return err(413, "request too large", "too_large")
        except (ValueError, UnicodeDecodeError):
            return err(400, "invalid JSON body", "bad_json")
        if not sec.try_pair(ip, str(body.get("code", ""))[:32]):
            return err(403, "wrong or expired pairing code", "pair")
        token, csrf = sec.create_session("paired", ip)
        resp = JSONResponse({"ok": True})
        set_session_cookies(resp, token, csrf)
        return resp

    @api
    def logout(request, body):
        sec.logout(request.cookies.get(COOKIE))
        resp = JSONResponse({"ok": True})
        resp.delete_cookie(COOKIE, path="/", secure=sec.https, httponly=True, samesite="strict")
        resp.delete_cookie(CSRF_COOKIE, path="/", secure=sec.https, samesite="strict")
        return resp

    @api
    def sessions_list(request, body):
        require_owner(request)
        return {"sessions": sec.list_sessions(request.cookies.get(COOKIE))}

    @api
    def session_revoke(request, body):
        require_owner(request)
        if not sec.revoke(request.path_params["sid"]):
            raise ApiError(404, "no such session")
        return {"ok": True, "sessions": sec.list_sessions(request.cookies.get(COOKIE))}

    @api
    def lan_info(request, body):
        if not is_local(request):
            raise ApiError(403, "only available on the computer running Undertone")
        return {"lan": sec.lan, "url": lan_url, "code": sec.current_code(), "expires": sec.code_expires(),
                "devices": sec.device_count(), "https": https}

    async def lan_qr(request: Request):
        if not is_local(request) or not sec.lan or not lan_url:
            return err(404, "not available", "not_available")
        if not is_local(request):
            return err(404, "not available", "not_available")
        import segno
        qr = segno.make(f"{lan_url}/#/pair/{sec.current_code()}", error="m")
        import io
        buf = io.BytesIO()
        qr.save(buf, kind="svg", scale=6, border=2, dark="#111111", light="#ffffff", xmldecl=False,
                svgns=True, nl=False)
        return Response(buf.getvalue(), media_type="image/svg+xml", headers={"Cache-Control": "no-store"})

    @api
    def lan_rotate(request, body):
        if not is_local(request):
            raise ApiError(403, "only available on the computer running Undertone")
        if body.get("revoke"):
            sec.revoke_all(keep_kind="local")
        return {"code": sec.rotate_code() if sec.lan else None, "devices": sec.device_count()}

    # ---------------------------------------------------------------- state
    def state_payload(request):
        s = config.load_settings()
        c = con()
        try:
            counts = storage.counts(c)
            art_counts = storage.art_counts(c)
        finally:
            c.close()
        prov = s["provider"]
        pspec = providers.SPECS.get(prov)
        return {
            "version": __version__,
            "moods": MOODS,
            "mood_colors": builder.MOOD_COLORS,
            "redirect_uri": redirect_uri,
            "hosted": {"base_url": sec.hosted["base_url"], "email": request.scope.get("state", {}).get("access_email")}
            if sec.hosted else None,
            "client_id_set": bool(config.client_id()),
            "logged_in": spotify.logged_in(),
            "scopes_ok": "ugc-image-upload" in spotify.granted_scopes(),
            "local": is_owner(request),
            "lan": sec.lan,
            "counts": counts,
            "art": art_counts,
            "settings": {
                "provider": prov, "provider_label": pspec.label if pspec else prov,
                "analysis": s["analysis"], "lyrics": s["lyrics"], "ui": s["ui"], "spotify": s["spotify"],
                "covers": s["covers"],
                "onboarded": bool(s.get("onboarded")),
            },
            "provider_ready": _provider_ready(s),
            "sources": _sources_summary(),
            "ytmusic": lyrics.ytmusic_available(),
            "keystore": keystore.backend_name(),
            "jobs_running": [j for j in mgr.list(10) if j["status"] == "running"],
            "data_dir": str(config.data_dir()) if is_owner(request) else None,
        }

    def _sources_summary() -> list[dict]:
        out = []
        for sid, cls in sources.CLASSES.items():
            try:
                src = sources.get(sid, redirect_for(sid))
                connected = src.connected()
            except Exception:
                connected = False
            if cls.spec.feature_flag and not sources.settings_for(sid).get("enabled"):
                continue
            out.append({"id": sid, "label": cls.spec.label, "connected": connected, "library": cls.spec.library,
                        "create": cls.spec.create, "cover": cls.spec.cover, "export": cls.spec.export})
        return out

    def _provider_ready(s) -> bool:
        try:
            p = providers.get(s["provider"], s)
            p.check_ready()
            return True
        except providers.ProviderError:
            return False

    @api
    def state(request, body):
        return state_payload(request)

    @api
    def put_settings(request, body):
        allowed = {}
        a = body.get("analysis") if isinstance(body.get("analysis"), dict) else {}
        lyr = body.get("lyrics") if isinstance(body.get("lyrics"), dict) else {}
        sp = body.get("spotify") if isinstance(body.get("spotify"), dict) else {}
        # Privacy/compliance switches are owner-only: for other devices they're ignored (and reported),
        # so the rest of the save still goes through.
        ignored = []
        if not is_owner(request):
            a, lyr = dict(a), dict(lyr)
            for d, prefix, keys in ((a, "analysis", ("send_metadata",)), (lyr, "lyrics", ("ytmusic", "netease", "full_view_hosted")),
                                    (sp, "spotify", tuple(sp))):
                for k in keys:
                    if k in d:
                        ignored.append(f"{prefix}.{k}")
                        d.pop(k, None)
            if "analysis" in body:
                body = dict(body, analysis=a)
            sp = {}
        if "analysis" in body:
            allowed["analysis"] = {k: v for k, v in {
                "batch_size": _int(a.get("batch_size"), None, 1, 50),
                "concurrency": _int(a.get("concurrency"), None, 1, 8),
                "max_chars": _int(a.get("max_chars"), None, 500, 12000),
                "send_metadata": bool(a["send_metadata"]) if "send_metadata" in a else None,
            }.items() if v is not None}
        if lyr:
            allowed["lyrics"] = {}
            w = _int(lyr.get("workers"), None, 1, 8)
            if w:
                allowed["lyrics"]["workers"] = w
            for k in ("ytmusic", "netease", "full_view_hosted"):
                if k in lyr:
                    allowed["lyrics"][k] = bool(lyr[k])
        cov = body.get("covers") if isinstance(body.get("covers"), dict) else {}
        if cov and not is_owner(request):
            ignored += [f"covers.{k}" for k in cov]  # downloading images is the owner's privacy choice
        elif cov:
            allowed["covers"] = {}
            if "enabled" in cov:
                allowed["covers"]["enabled"] = bool(cov["enabled"])
            mb = _int(cov.get("cache_mb"), None, 20, 5000)
            if mb:
                allowed["covers"]["cache_mb"] = mb
        if "auto_delete_on_revoke" in sp:
            allowed["spotify"] = {"auto_delete_on_revoke": bool(sp["auto_delete_on_revoke"])}
        if "ui" in body:
            ui = body["ui"]
            allowed["ui"] = {}
            if ui.get("lang") in ("en", "ar"):
                allowed["ui"]["lang"] = ui["lang"]
            if ui.get("theme") in ("system", "dark", "light"):
                allowed["ui"]["theme"] = ui["theme"]
        if "provider" in body:
            providers.spec(body["provider"])
            allowed["provider"] = body["provider"]
        if "onboarded" in body:
            allowed["onboarded"] = bool(body["onboarded"])
        config.update_settings(allowed)
        out = state_payload(request)
        out["ignored"] = ignored
        return out

    # -------------------------------------------------------------- spotify
    @api
    def set_client_id(request, body):
        require_owner(request)
        cid = str(body.get("client_id", "")).strip()
        if not re.fullmatch(r"[0-9a-fA-F]{32}", cid):
            raise ApiError(400, "a Spotify Client ID is 32 hexadecimal characters")
        config.update_settings({"client_id": cid})
        return {"ok": True}

    @api
    def spotify_login(request, body):
        if not is_owner(request):
            raise ApiError(403, "Sign in to Spotify on the computer running Undertone "
                                f"(Spotify redirects to {redirect_uri}).", "local_only")
        cid = config.client_id()
        if not cid:
            raise ApiError(400, "save your Spotify Client ID first")
        url, verifier, st = spotify.auth_url(cid, redirect_uri)
        remember_state(st, verifier, "spotify")
        return {"url": url}

    async def callback(request: Request):
        q = request.query_params
        st = q.get("state", "")
        pending = take_state(st, "spotify")
        if not pending or "code" not in q:
            reason = q.get("error") or "the sign-in link expired or was already used"
            return HTMLResponse(_callback_page(False, reason), status_code=400)
        try:
            await run_in_threadpool(spotify.exchange_code, config.client_id(), q["code"], pending["verifier"],
                                    redirect_uri)
            me = await run_in_threadpool(lambda: spotify.Spotify().me())
            who = me.get("display_name") or me.get("id") or "you"
        except spotify.SpotifyError as e:
            return HTMLResponse(_callback_page(False, str(e)), status_code=502)
        return HTMLResponse(_callback_page(True, who))

    @api
    def spotify_logout(request, body):
        require_owner(request)
        spotify.logout()
        return {"ok": True}

    @api
    def delete_data(request, body):
        require_owner(request)
        if body.get("confirm") != "DELETE":
            raise ApiError(400, "confirmation missing")
        if mgr.running():
            raise ApiError(409, "stop running jobs first")
        c = con()
        try:
            storage.delete_spotify_data(c)
        finally:
            c.close()
        spotify.logout()
        return {"ok": True}

    # -------------------------------------------------------------- library
    @api
    def library(request, body):
        qp = request.query_params
        moods = {}
        for spec_ in qp.getlist("mood"):
            moods.update(catalog.parse_mood_filters([spec_]))
        emin = _int(qp.get("energy_min"), None, 1, 5)
        emax = _int(qp.get("energy_max"), None, 1, 5)
        c = con()
        try:
            items, total = catalog.query(
                c, q=qp.get("q", "")[:200], langs=[x for x in qp.get("lang", "").split(",") if x],
                moods=moods, any_mood=qp.get("any") == "1", theme=qp.get("theme", "")[:100],
                energy_min=emin, energy_max=emax, status=qp.get("status", ""),
                sources=[x for x in qp.get("source", "").split(",") if x in sources.SPECS],
                sort=qp.get("sort", "added"), offset=_int(qp.get("offset"), 0, 0),
                limit=_int(qp.get("limit"), 60, 1, 200))
        finally:
            c.close()
        return {"items": items, "total": total}

    @api
    def facets(request, body):
        c = con()
        try:
            return catalog.facets(c)
        finally:
            c.close()

    @api
    def track(request, body):
        c = con()
        try:
            d = catalog.detail(c, _tid(request))
        finally:
            c.close()
        if not d:
            raise ApiError(404, "song not found")
        if sec.hosted and d.get("lyrics") and not config.load_settings()["lyrics"].get("full_view_hosted"):
            # Compliance: over the internet, show only the opening lines unless the owner opts in.
            lines = [ln for ln in d["lyrics"].splitlines() if ln.strip()]
            d["lyrics"] = "\n".join(lines[:4])
            d["lyrics_truncated"] = len(lines) > 4
            if d.get("lyrics_lines"):
                d["lyrics_lines"] = [ln for ln in d["lyrics_lines"] if ln["text"]][:4]
        return d

    async def track_art(request: Request):
        """A song's cover from the disk cache (fetched on a miss). The image URL comes only from the
        database; see undertone.art for the host allowlist and checks."""
        tid = request.path_params["tid"]
        if not _TRACK_ID.match(tid):
            return err(400, "bad track id", "bad_request")
        size = 64 if request.query_params.get("s") == "64" else 300

        def load():
            c = con()
            try:
                return art.image_for(c, tid, size, wait=False)
            finally:
                c.close()
        try:
            got = await run_in_threadpool(load)
        except art.Busy:  # never park a shared worker thread on a slow CDN; the UI shows its swatch
            resp = err(503, "covers are busy, try again shortly", "busy")
            resp.headers["Retry-After"] = "5"
            resp.headers["Cache-Control"] = "no-store"
            return resp
        if not got:
            return err(404, "no cover", "not_found")
        data, ctype, ver = got
        etag = f'"{ver}-{size}-{hashlib.sha256(data).hexdigest()[:12]}"'
        # The URL carries ?v=<version>: a matching version may be cached for a long time (private: behind auth).
        cache = ("private, max-age=31536000, immutable" if request.query_params.get("v") == ver
                 else "private, max-age=3600")
        headers = {"Cache-Control": cache, "ETag": etag, "X-Content-Type-Options": "nosniff",
                   "Content-Disposition": "inline", "Content-Security-Policy": "default-src 'none'; sandbox"}
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers=headers)
        return Response(data, media_type=ctype, headers=headers)

    def _full_lyrics_allowed() -> bool:
        return not sec.hosted or bool(config.load_settings()["lyrics"].get("full_view_hosted"))

    @api
    def track_lyrics_file(request, body):
        """One song's lyrics as an .lrc file (synced when we have timings), for the user's own player."""
        tid = _tid(request)
        if not _full_lyrics_allowed():
            raise ApiError(403, "full lyrics are turned off for this hosted Undertone", "lyrics_hidden")
        c = con()
        try:
            r = c.execute("SELECT t.name, t.artists, t.album, t.duration_ms, l.plain, l.lrc FROM tracks t "
                          "JOIN lyrics l ON l.track_id=t.id WHERE t.id=? AND l.status='found'", (tid,)).fetchone()
        finally:
            c.close()
        if not r:
            raise ApiError(404, "this song has no lyrics yet")
        text_ = lyrics.lrc_file(r["name"], storage.jl(r["artists"], []), r["album"], r["duration_ms"],
                                r["lrc"], r["plain"])
        from urllib.parse import quote
        name = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "", f"{', '.join(storage.jl(r['artists'], []))} - {r['name']}")[:120]
        return Response(text_.encode("utf-8"), media_type="text/plain; charset=utf-8", headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name.strip() or 'lyrics')}.lrc",
            "Cache-Control": "no-store"})

    @api
    def track_override(request, body):
        tid = _tid(request)
        patch = {}
        if isinstance(body.get("moods"), dict):
            patch["moods"] = {m: _int(v, 0, 0, 3) for m, v in body["moods"].items() if m in MOODS}
        if isinstance(body.get("themes"), list):
            patch["themes"] = [str(t)[:60] for t in body["themes"]][:8]
        if isinstance(body.get("languages"), list):
            patch["languages"] = [str(x)[:3] for x in body["languages"]][:4]
        if "energy" in body:
            patch["energy"] = _int(body["energy"], None, 1, 5)
        if "summary" in body:
            patch["summary"] = str(body["summary"])[:400]
        c = con()
        try:
            if not c.execute("SELECT 1 FROM tracks WHERE id=?", (tid,)).fetchone():
                raise ApiError(404, "song not found")
            analysis.apply_override(c, tid, patch)
            return catalog.detail(c, tid)
        finally:
            c.close()

    @api
    def track_reanalyse(request, body):
        tid = _tid(request)
        s = config.load_settings()
        prov = providers.get(s["provider"], s)
        prov.check_ready()
        c = con()
        try:
            rows = analysis.pending_rows(c, track_ids=[tid])
            if not rows:
                raise ApiError(404, "song not found")
            r = rows[0]
            if r["lstatus"] == "instrumental":
                analysis.store(c, analysis.instrumental_analysis(tid), "local", "", force=True)
            else:
                if not (r["lstatus"] == "found" and r["plain"]) and not s["analysis"]["send_metadata"]:
                    raise ApiError(400, "this song has no lyrics; turn on 'send song titles' in Settings to let "
                                        "the AI judge it from its title")
                out, usage, missing = analysis.analyse_batch(prov, [r], s["analysis"]["send_metadata"],
                                                             s["analysis"]["max_chars"])
                if not out:
                    raise ApiError(502, "the model returned no usable analysis", "provider")
                analysis.store(c, out[0], prov.spec.id, prov.model, force=True)
            c.commit()
            return catalog.detail(c, tid)
        finally:
            c.close()

    @api
    def track_lyrics(request, body):
        tid = _tid(request)
        c = con()
        try:
            row = c.execute("SELECT * FROM tracks WHERE id=?", (tid,)).fetchone()
            if not row:
                raise ApiError(404, "song not found")
            action = body.get("action")
            if action in ("refetch", "wrong"):
                lset = config.load_settings()["lyrics"]
                if action == "wrong":  # remember this record as wrong for the song, then try the next one
                    storage.mark_lyrics_wrong(c, tid)
                exclude = storage.wrong_lyrics(c, tid)
                res = lyrics.fetch_one(row, bool(lset.get("ytmusic")), use_netease=bool(lset.get("netease")),
                                       exclude=exclude)
                if action == "wrong" and res[1] not in ("found", "instrumental"):
                    res = (tid, "not_found", None, None, 0, None, None, None)  # never keep the wrong text
                lyrics.store_result(c, *res)
                if action == "wrong":  # the analysis read the wrong words
                    c.execute("DELETE FROM analysis WHERE track_id=? AND COALESCE(edited,0)=0", (tid,))
            else:
                text = str(body.get("text") or "").strip()
                status = "instrumental" if body.get("instrumental") else "found"
                if status == "found" and not text:
                    raise ApiError(400, "paste the lyrics or mark the song as instrumental")
                lrc = text[:60000] if status == "found" and lyrics.is_lrc(text) else None
                plain = lyrics.lrc_to_plain(lrc) if lrc else text
                storage.save_lyrics(c, tid, status, "manual", plain[:20000] or None, 0, lrc=lrc, ref="manual")
                c.execute("DELETE FROM analysis WHERE track_id=? AND COALESCE(edited,0)=0", (tid,))
            c.commit()
            return catalog.detail(c, tid)
        finally:
            c.close()

    # ------------------------------------------------------------ providers
    @api
    def provider_list(request, body):
        return {"providers": providers.public_list(), "keystore": keystore.backend_name()}

    @api
    def provider_put(request, body):
        pid = request.path_params["pid"]
        spec_ = _spec(pid)
        if {"api_key", "base_url", "price_in", "price_out"} & set(body):
            require_owner(request)  # keys, server URLs and prices: owner only
        current = config.load_settings()
        cur_url = ((current.get("providers") or {}).get(pid) or {}).get("base_url") or spec_.base_url
        new_url = cur_url
        pset = {}
        if "model" in body:
            pset["model"] = str(body["model"]).strip()[:120]
        if "base_url" in body and spec_.kind != "claude_code":
            try:
                new_url = urlpolicy.check(pid, str(body["base_url"]).strip() or spec_.base_url, spec_.base_url)
            except providers.ProviderError as e:
                raise ApiError(400, str(e), "bad_url")
            pset["base_url"] = new_url
        for k in ("price_in", "price_out"):
            if k in body:
                v = body[k]
                if v in (None, ""):
                    pset[k] = None
                else:
                    f = float(v)
                    if not math.isfinite(f) or f < 0:
                        raise ApiError(400, "prices must be positive numbers")
                    pset[k] = f
        patch = {"providers": {pid: pset}}
        if body.get("activate"):
            patch["provider"] = pid
        config.update_settings(patch)
        if spec_.kind != "claude_code":
            if "api_key" in body:
                keystore.set_key(pid, str(body["api_key"]), new_url)  # bound to this exact server URL
            elif urlpolicy.normalise(new_url) != urlpolicy.normalise(cur_url):
                keystore.delete_key(pid)  # a key never follows the provider to a new server
        return {"providers": providers.public_list()}

    @api
    def provider_delete_key(request, body):
        require_owner(request)
        pid = request.path_params["pid"]
        _spec(pid)
        keystore.delete_key(pid)
        return {"providers": providers.public_list()}

    @api
    def provider_test(request, body):
        require_owner(request)
        pid = request.path_params["pid"]
        _spec(pid)
        prov = providers.get(pid)
        t0 = time.time()
        comp = prov.complete("Reply with JSON only.", 'Return {"ok": true}.', max_tokens=200)
        ok = '"ok"' in comp.text.replace(" ", "") or "true" in comp.text.lower()
        return {"ok": ok, "model": comp.model or prov.model, "ms": int((time.time() - t0) * 1000),
                "input_tokens": comp.input_tokens, "output_tokens": comp.output_tokens}

    @api
    def provider_detect(request, body):
        """Local AI tools on the machine running Undertone (Claude Code, Ollama, LM Studio). Hosted mode never
        probes anything: the answer just says these need the machine running Undertone."""
        require_owner(request)
        only = request.query_params.get("only") or None
        if only and only not in ("claude_code", "ollama", "lmstudio"):
            raise ApiError(404, "unknown local provider", "not_found")
        from undertone.providers import detect
        return {"hosted": bool(sec.hosted),
                "results": detect.detect(config.load_settings(), only=only, hosted=bool(sec.hosted))}

    @api
    def provider_models(request, body):
        require_owner(request)
        _spec(request.path_params["pid"])
        prov = providers.get(request.path_params["pid"])
        if prov.spec.needs_key and not prov.api_key:
            return {"models": prov.spec.suggested_models}
        try:
            return {"models": prov.list_models() or prov.spec.suggested_models}
        except providers.ProviderError as e:
            return {"models": prov.spec.suggested_models, "error": str(e)}

    # ---------------------------------------------------------------- jobs
    @api
    def estimate(request, body):
        s = config.load_settings()
        prov = providers.get(body.get("provider") or s["provider"], s)
        c = con()
        try:
            return analysis.estimate(c, prov, s, limit=_int(body.get("limit"), None, 1))
        finally:
            c.close()

    @api
    def job_list(request, body):
        return {"jobs": mgr.list(30)}

    @api
    def job_start(request, body):
        kind = body.get("kind")
        params = {}
        if kind == "sync":
            params["full"] = bool(body.get("full"))
            sid = body.get("source")
            if sid:
                if sid not in sources.CLASSES or not sources.CLASSES[sid].spec.library:
                    raise ApiError(404, "unknown library source", "not_found")
                if not sources.get(sid).connected():
                    raise ApiError(409, f"connect {sources.SPECS[sid].label} first", "source_not_connected")
                params["source"] = sid
            elif not any(sources.get(k).connected() for k, c in sources.CLASSES.items() if c.spec.library):
                raise ApiError(409, "connect a music source first", "spotify_auth")
        elif kind == "lyrics":
            params["retry_missing"] = bool(body.get("retry_missing"))
        elif kind == "art":
            if not art.enabled():
                raise ApiError(409, "covers are turned off in Settings", "covers_off")
        elif kind == "analysis":
            lim = _int(body.get("limit"), None, 1)
            if lim:
                params["limit"] = lim
            if body.get("retry_failed"):
                params["retry_failed"] = True
            if body.get("provider"):
                providers.spec(body["provider"])
                params["provider"] = body["provider"]
            s = config.load_settings()
            providers.get(params.get("provider") or s["provider"], s).check_ready()
        else:
            raise ApiError(400, "unknown job kind")
        try:
            return mgr.start(kind, params)
        except RuntimeError as e:
            raise ApiError(409, str(e), "busy")

    @api
    def job_cancel(request, body):
        return {"ok": mgr.cancel(request.path_params["jid"])}

    @api
    def job_resume(request, body):
        try:
            return mgr.resume(request.path_params["jid"])
        except KeyError:
            raise ApiError(404, "job not found")
        except RuntimeError as e:
            raise ApiError(409, str(e), "busy")

    @api
    def claude_export(request, body):
        if not is_owner(request):
            raise ApiError(403, "only available on the computer running Undertone")
        c = con()
        try:
            return analysis.export_pending(c, batch_size=_int(body.get("batch_size"), 25, 1, 100))
        finally:
            c.close()

    @api
    def claude_import(request, body):
        if not is_owner(request):
            raise ApiError(403, "only available on the computer running Undertone")
        c = con()
        try:
            return analysis.import_results(c, [config.batch_dir()])
        finally:
            c.close()

    # -------------------------------------------------------------- builder
    @api
    def build_preview(request, body):
        text = str(body.get("prompt") or "")[:600]
        overrides = {}
        if isinstance(body.get("languages"), list):
            overrides["languages"] = [str(x)[:3] for x in body["languages"]][:6]
        if isinstance(body.get("moods"), dict):
            overrides["moods"] = {m: float(v) for m, v in body["moods"].items() if m in MOODS and float(v) > 0}
        c = con()
        try:
            res = builder.preview(c, text, size=_int(body.get("size"), None, 5, 100), overrides=overrides)
        finally:
            c.close()
        res["colors"] = builder.palette(res["tracks"])
        return res

    @api
    def build_refine(request, body):
        text = str(body.get("prompt") or "").strip()[:600]
        if not text:
            raise ApiError(400, "describe the playlist first")
        s = config.load_settings()
        prov = providers.get(s["provider"], s)
        prov.check_ready()
        c = con()
        try:
            intent = builder.parse_request(text)
            if body.get("size"):
                intent["size"] = _int(body["size"], 30, 5, 100)
            if isinstance(body.get("languages"), list) and body["languages"]:
                intent["languages"] = [str(x)[:3] for x in body["languages"]][:6]
            cands = builder.candidates(c, intent, limit=150)
            if not cands:
                raise ApiError(404, "no analysed songs match yet; try a broader request")
            r = builder.refine(prov, text, cands, intent["size"], s["analysis"]["send_metadata"])
        finally:
            c.close()
        r["colors"] = builder.palette(r["tracks"])
        return r

    @api
    def playlists(request, body):
        c = con()
        try:
            rows = c.execute("SELECT * FROM playlists ORDER BY created_at DESC LIMIT 200").fetchall()
        finally:
            c.close()
        return {"playlists": [dict(dict(r), track_ids=storage.jl(r["track_ids"], []),
                                   colors=storage.jl(r["colors"], [])) for r in rows]}

    @api
    def playlist_create(request, body):
        name = str(body.get("name") or "").strip()[:100]
        if not name:
            raise ApiError(400, "give the playlist a name")
        ids = [t for t in body.get("track_ids") or [] if isinstance(t, str) and _TRACK_ID.match(t)]
        if not ids:
            raise ApiError(400, "the playlist is empty")
        cover = body.get("cover_jpeg")
        if cover:
            cover = str(cover)
            if cover.startswith("data:"):
                cover = cover.split(",", 1)[-1]
            try:
                raw = base64.b64decode(cover, validate=True)
            except (binascii.Error, ValueError):
                raise ApiError(400, "cover must be base64 JPEG")
            if not raw.startswith(b"\xff\xd8") or len(cover) > 256_000:
                raise ApiError(400, "cover must be a JPEG under 256 KB")
        dest = str(body.get("destination") or "spotify")
        if dest not in sources.CLASSES or not sources.CLASSES[dest].spec.create:
            raise ApiError(400, "choose a platform that can create playlists", "bad_destination")
        desc = str(body.get("description") or "")[:300]
        c = con()
        try:
            src = sources.get(dest, redirect_for(dest))
            if not src.connected():
                raise ApiError(409, f"connect {src.spec.label} first",
                               "spotify_auth" if dest == "spotify" else "source_not_connected")
            known = {r["id"] for r in c.execute(f"SELECT id FROM tracks WHERE id IN ({','.join('?' * len(ids))})", ids)}
            res = sources.resolve(c, [i for i in ids if i in known], dest, src=src, search=bool(body.get("search", True)))
            by_id = {m["id"]: m["target"] for m in res["matched"]}
            targets = []
            for i in ids:  # keep the setlist order
                if i in by_id:
                    targets.append(by_id[i])
                elif dest == "spotify" and i not in known and re.fullmatch(r"[A-Za-z0-9]{22}", i):
                    targets.append(i)  # a bare Spotify id (CLI/API callers)
            if not targets:
                raise ApiError(409, "none of these songs could be found on " + src.spec.label, "nothing_matched")
            if dest == "spotify":
                r = spotify.create_playlist(name, targets, desc, public=bool(body.get("public")),
                                            cover_jpeg_b64=cover or None)
            else:
                r = src.create_playlist(name, targets, desc, public=bool(body.get("public")),
                                        cover_jpeg_b64=cover if src.spec.cover else None)
            r["unmatched"] = res["unmatched"]
            colors = [m for m in (body.get("colors") or []) if m in MOODS][:6]
            cur = c.execute("""INSERT INTO playlists(spotify_id,name,description,prompt,track_ids,url,public,
                               cover_set,colors,created_at,destination) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                            (r.get("playlist_id") or r.get("id"), name, desc, str(body.get("prompt") or "")[:600],
                             json.dumps(ids), r["url"], int(bool(r.get("public"))), int(bool(r.get("cover_set"))),
                             json.dumps(colors), time.time(), dest))
            c.commit()
            r["id"] = cur.lastrowid
            r["destination"] = dest
        except sources.NotConnected as e:
            raise ApiError(409, str(e), "source_not_connected")
        except sources.SourceError as e:
            raise ApiError(502 if e.code == "source" else 409, str(e), e.code)
        finally:
            c.close()
        return r

    @api
    def playlist_delete(request, body):
        pid = _int(request.path_params["pid"], None)
        c = con()
        try:
            row = c.execute("SELECT * FROM playlists WHERE id=?", (pid,)).fetchone()
            if not row:
                raise ApiError(404, "not found")
            unfollowed = False
            if body.get("unfollow") and row["spotify_id"] and (row["destination"] or "spotify") == "spotify":
                unfollowed = spotify.unfollow_playlist(row["spotify_id"])
            c.execute("DELETE FROM playlists WHERE id=?", (pid,))
            c.commit()
        finally:
            c.close()
        return {"ok": True, "unfollowed": unfollowed}

    # ------------------------------------------------------- music sources
    def _source(sid) -> "sources.MusicSource":
        if sid not in sources.CLASSES:
            raise ApiError(404, "unknown or unsupported music source", "not_found")
        return sources.get(sid, redirect_for(sid))

    @api
    def sources_list(request, body):
        c = con()
        try:
            return {"sources": sources.public_list(c, redirect_for, owner=is_owner(request)),
                    "destinations": sources.DESTINATIONS,
                    "local_tags": sources.local.mutagen_available() if hasattr(sources, "local") else False}
        finally:
            c.close()

    _CLIENT_ID = re.compile(r"^[A-Za-z0-9._-]{8,200}$")

    @api
    def source_put(request, body):
        require_owner(request)
        sid = request.path_params["sid"]
        src = _source(sid)
        patch, secret_saved = {}, []

        def text(key, rx, msg, maxlen=200):
            v = str(body.get(key) or "").strip()[:maxlen]
            if v and not re.fullmatch(rx, v):
                raise ApiError(400, msg, "bad_value")
            return v

        if sid == "spotify" and "client_id" in body:
            cid = text("client_id", r"[0-9a-fA-F]{32}", "a Spotify Client ID is 32 hexadecimal characters")
            config.update_settings({"client_id": cid})
        if sid in ("youtube", "tidal"):
            if "client_id" in body:
                v = str(body.get("client_id") or "").strip()
                if v and not _CLIENT_ID.match(v):
                    raise ApiError(400, "that doesn't look like an OAuth client ID", "bad_value")
                if v != src.client_id():
                    src.disconnect()  # a new client means new consent
                patch["client_id"] = v
            if "client_secret" in body:
                keystore.set_key(f"source:{sid}", str(body.get("client_secret") or ""), src.TOKEN_URL)
                secret_saved.append("client_secret")
        if sid == "youtube" and "music_only" in body:
            patch["music_only"] = bool(body["music_only"])
        if sid == "tidal" and "country" in body:
            patch["country"] = text("country", r"[A-Za-z]{2}", "use a 2-letter country code", 2).upper()
        if sid == "lastfm":
            if "username" in body:
                patch["username"] = text("username", r"[A-Za-z][\w.-]{1,30}", "that isn't a Last.fm username", 31)
            if "api_key" in body:
                k = text("api_key", r"[0-9a-fA-F]{32}", "a Last.fm API key is 32 hexadecimal characters", 32)
                keystore.set_key("source:lastfm", k, sources.lastfm.API)
                secret_saved.append("api_key")
        if sid == "local" and "folder" in body:
            f = str(body.get("folder") or "").strip()
            if f:
                try:
                    f = str(_check_folder(f))
                except ApiError as e:
                    raise ApiError(400, str(e), "bad_value")
            patch["folder"] = f
        if sid == "apple":
            if "enabled" in body:
                patch["enabled"] = bool(body["enabled"])
            for k in ("team_id", "key_id"):
                if k in body:
                    patch[k] = text(k, r"[A-Z0-9]{10}", f"the Apple {k.replace('_', ' ').upper()} is 10 capital "
                                                        f"letters/digits", 10)
            if "storefront" in body:
                patch["storefront"] = text("storefront", r"[a-z]{2}", "use a 2-letter storefront like us", 2)
            if "private_key" in body:
                pem = str(body.get("private_key") or "").strip()
                if pem:
                    sources.apple.developer_token("ABCDEFGHIJ", "ABCDEFGHIJ", pem)  # validates the key
                keystore.set_key(sources.apple.KEY_ID, pem, sources.apple.API)
                secret_saved.append("private_key")
            if "music_user_token" in body:
                tok = str(body.get("music_user_token") or "").strip()
                if tok and not re.fullmatch(r"[A-Za-z0-9+/=._-]{20,4096}", tok):
                    raise ApiError(400, "that doesn't look like a Music User Token", "bad_value")
                keystore.set_key(sources.apple.USER_TOKEN_ID, tok, sources.apple.API)
                secret_saved.append("music_user_token")
        if patch:
            sources.save_settings_for(sid, patch)
        c = con()
        try:
            return {"sources": sources.public_list(c, redirect_for, owner=True), "saved_secrets": secret_saved}
        finally:
            c.close()

    @api
    def source_connect(request, body):
        require_owner(request)
        sid = request.path_params["sid"]
        src = _source(sid)
        if sid == "spotify":
            return _spotify_auth()
        if isinstance(src, sources.base.OAuthSource):
            extra = src.WRITE_SCOPE if sid == "youtube" and body.get("write") else ""
            url, verifier, st = src.auth_url(extra_scopes=extra)
            remember_state(st, verifier, sid)
            return {"url": url}
        if sid == "apple":
            if not src.enabled():
                raise ApiError(409, "turn on Apple Music first (it needs an Apple Developer membership)", "disabled")
            return {"url": "/connect/apple", "popup": True}
        if not src.configured():
            raise ApiError(400, "fill in the settings for this source first", "not_configured")
        return {"connected": True}

    def _spotify_auth():
        cid = config.client_id()
        if not cid:
            raise ApiError(400, "save your Spotify Client ID first", "not_configured")
        url, verifier, st = spotify.auth_url(cid, redirect_uri)
        remember_state(st, verifier, "spotify")
        return {"url": url}

    @api
    def source_disconnect(request, body):
        require_owner(request)
        sid = request.path_params["sid"]
        src = _source(sid)
        src.disconnect()
        if body.get("forget_credentials"):
            src.forget_credentials()
        removed = 0
        if body.get("delete_data"):
            c = con()
            try:
                removed = storage.delete_source_data(c, sid)
            finally:
                c.close()
        return {"ok": True, "removed": removed}

    def _check_folder(f: str) -> Path:
        pth = Path(f).expanduser()
        if not pth.is_absolute():
            raise ApiError(400, "enter the full path of the folder (for example C:\\Users\\you\\Music or "
                                "/home/you/Music)", "not_absolute")
        if not pth.exists():
            raise ApiError(400, "that folder doesn't exist on the computer running Undertone", "missing")
        if not pth.is_dir():
            raise ApiError(400, "that's a file, not a folder", "not_dir")
        pth = pth.resolve()
        if sec.hosted and _system_folder(pth):
            raise ApiError(400, "choose your music folder, not a system folder", "system")
        return pth

    @api
    def local_folder_check(request, body):
        """Validate a music folder before saving it: exists, readable, how many supported audio files."""
        require_owner(request)
        f = str(body.get("folder") or "").strip()
        if not f:
            raise ApiError(400, "enter a folder path", "empty")
        pth = _check_folder(f)
        return {"folder": str(pth), **sources.local.survey(pth)}

    @api
    def local_folder_suggest(request, body):
        """The usual Music folder of the account running Undertone, if it exists (local mode only)."""
        require_owner(request)
        if sec.hosted:
            return {"suggestions": []}
        home = Path.home()
        cands = [home / "Music", home / "music", home / "Musik", home / "Musique", home / "Música"]
        import os as _os
        out, keys = [], set()
        for c in cands:
            try:
                if not c.is_dir():
                    continue
                real = c.resolve()
            except OSError:
                continue
            key = _os.path.normcase(str(real))  # "Music" and "music" are one folder on Windows and macOS
            if key not in keys:
                keys.add(key)
                out.append(str(real))
        return {"suggestions": out[:3], "os": sys.platform}

    @api
    def source_import(request, body):
        """Import a song list file (transfer-tool CSV/TXT) as this platform's library songs. Parsed here."""
        require_owner(request)
        sid = request.path_params["sid"]
        src = _source(sid)
        if not src.spec.file_import:
            raise ApiError(400, "this platform imports its songs itself", "bad_value")
        if src.spec.feature_flag and not sources.settings_for(sid).get("enabled"):
            raise ApiError(409, f"turn on {src.spec.label} first", "disabled")
        rows = sources.transfer.parse_list(body.get("text"))
        c = con()
        try:
            res = sources.transfer.import_rows(c, sid, rows)
            total = c.execute("SELECT COUNT(*) FROM tracks WHERE source=? AND liked=1 AND source_id LIKE 'f-%'",
                              (sid,)).fetchone()[0]
            sources.save_settings_for(sid, {"imported": total})
            return {**res, "sources": sources.public_list(c, redirect_for, owner=True)}
        finally:
            c.close()

    async def source_callback(request: Request):
        sid = request.path_params["sid"]
        q = request.query_params
        st = q.get("state", "")
        pending = take_state(st, sid) if sid in sources.CLASSES else None
        if not pending or "code" not in q:
            reason = q.get("error") or "the sign-in link expired or was already used"
            return HTMLResponse(_callback_page(False, reason[:200], sources.SPECS.get(sid).label
                                               if sid in sources.SPECS else "music service"), status_code=400)
        src = sources.get(sid, redirect_for(sid))
        try:
            await run_in_threadpool(src.exchange, q["code"], pending["verifier"])
        except sources.SourceError as e:
            return HTMLResponse(_callback_page(False, str(e), src.spec.label), status_code=502)
        return HTMLResponse(_callback_page(True, "your account", src.spec.label))

    @api
    def apple_developer_token(request, body):
        require_owner(request)
        src = _source("apple")
        if not src.enabled():
            raise ApiError(409, "Apple Music is turned off", "disabled")
        try:
            return {"developer_token": src.dev_token()}
        except sources.NotConnected as e:
            raise ApiError(409, str(e), "not_configured")

    async def apple_connect_page(request: Request):
        """Sandboxed page (opaque origin) that runs Apple's MusicKit JS. It gets the developer token inline,
        never calls our API, and hands the Music User Token to the opener (the Settings page) via postMessage;
        the opener checks the window and a one-time nonce, then saves it with its own CSRF-protected session."""
        if not is_owner(request) or not sources.settings_for("apple").get("enabled"):
            return PlainTextResponse("Not available", 404)
        nonce = request.query_params.get("nonce", "")
        if not re.fullmatch(r"[A-Za-z0-9_-]{16,64}", nonce):
            return PlainTextResponse("Open this page from Settings > Music sources", 400)
        try:
            dev = await run_in_threadpool(lambda: _source("apple").dev_token())
        except (sources.SourceError, ApiError) as e:
            return PlainTextResponse(f"Apple Music isn't set up: {e}", 409)
        import html as _html
        host = request.headers.get("host", "")
        origin = f"{'https' if sec.https else 'http'}://{host}"
        # Everything the page needs is inline: an opaque-origin page loading our /static files would be a
        # cross-origin (and, behind Cloudflare Access, cookie-less) request, so nothing is fetched from us.
        script_nonce = secrets.token_urlsafe(18)
        js = (STATIC / "js" / "apple-connect.js").read_text(encoding="utf-8").replace("</", "<\\/")
        style = ("body{margin:0;min-height:100vh;display:grid;place-items:center;background:#111014;color:#f1eef6;"
                 "font:16px/1.5 system-ui,sans-serif}main{max-width:520px;padding:32px;border:1px solid #2c2933;"
                 "border-radius:16px;background:#19171d}h1{margin:0 0 12px;font-size:28px}"
                 "button{font:inherit;padding:10px 18px;border-radius:999px;border:0;background:#c8a2ff;color:#111;"
                 "cursor:pointer}button:disabled{opacity:.5;cursor:default}")
        page = ("<!doctype html><html lang='en'><head><meta charset='utf-8'>"
                "<meta name='viewport' content='width=device-width,initial-scale=1'><title>Connect Apple Music</title>"
                f"<meta name='ut-dev-token' content='{_html.escape(dev)}'><meta name='ut-nonce' content='{nonce}'>"
                f"<meta name='ut-app-origin' content='{_html.escape(origin)}'><style>{style}</style>"
                "<script src='https://js-cdn.music.apple.com/musickit/v3/musickit.js' async></script>"
                f"<script nonce='{script_nonce}'>{js}</script></head>"
                "<body><main><h1>Connect Apple Music</h1>"
                "<p id='msg'>Loading MusicKit…</p><p><button id='go' disabled>"
                "Authorize with Apple</button></p></main></body></html>")
        csp = (f"sandbox allow-scripts allow-popups; default-src 'none'; "
               f"script-src 'nonce-{script_nonce}' https://js-cdn.music.apple.com; "
               "style-src 'unsafe-inline' https://*.apple.com; img-src data: https://*.mzstatic.com https://*.apple.com; "
               "connect-src https://*.apple.com; frame-src https://*.apple.com; font-src https://*.apple.com; "
               "object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
        return HTMLResponse(page, headers={"Content-Security-Policy": csp, "Cache-Control": "no-store",
                                           "Cross-Origin-Opener-Policy": "unsafe-none",
                                           "Cross-Origin-Resource-Policy": "same-origin"})

    def _ids(body):
        ids = [t for t in body.get("track_ids") or [] if isinstance(t, str) and _TRACK_ID.match(t)][:500]
        if not ids:
            raise ApiError(400, "the playlist is empty")
        return ids

    @api
    def playlist_match(request, body):
        dest = str(body.get("destination") or "")
        ids = _ids(body)
        c = con()
        try:
            if dest in ("m3u8", "csv", "transfer"):
                ents = sources.entries(c, ids)
                matched = [e for e in ents if dest != "m3u8" or e["path"]]
                return {"destination": dest, "matched": [{"id": e["id"], "title": e["title"], "artists": e["artists"],
                                                          "method": "file" if e.get("path") else "list"} for e in matched],
                        "unmatched": [{"id": e["id"], "title": e["title"], "artists": e["artists"], "reason": "no_file"}
                                      for e in ents if e not in matched], "searched": 0}
            src = _source(dest)
            if not src.spec.create:
                raise ApiError(400, "that platform can't create playlists", "bad_destination")
            if not src.connected():
                raise ApiError(409, f"connect {src.spec.label} first", "source_not_connected")
            res = sources.resolve(c, ids, dest, src=src, search=bool(body.get("search", True)),
                                  retry_unmatched=bool(body.get("retry_unmatched")),
                                  max_search=_int(body.get("max_search"), None, 0, 200))
            est = src.quota_estimate(len(res["matched"]), 0)
            if est:
                res["quota"] = est
            return res
        except sources.SourceError as e:
            raise ApiError(409, str(e), e.code)
        finally:
            c.close()

    @api
    def playlist_export(request, body):
        fmt = str(body.get("format") or "")
        if fmt not in ("m3u8", "csv", "transfer"):
            raise ApiError(400, "export as m3u8, csv or transfer", "bad_format")
        ids = _ids(body)
        name = re.sub(r"[^\w .()-]+", "", str(body.get("name") or "Undertone playlist"))[:80].strip() or "playlist"
        c = con()
        try:
            ents = sources.entries(c, ids)
        finally:
            c.close()
        if fmt == "m3u8":
            text_, missing = sources.export_m3u8(name, ents, root=sources.music_root())
            media = "audio/x-mpegurl; charset=utf-8"
        elif fmt == "transfer":  # for TuneMyMusic / Soundiiz / FreeYourMusic -> other music services
            text_, missing = sources.transfer.export_transfer_csv(ents, name), []
            media = "text/csv; charset=utf-8"
        else:
            text_, missing = sources.export_csv(ents), []
            media = "text/csv; charset=utf-8"
        from urllib.parse import quote
        ext = "csv" if fmt == "transfer" else fmt
        fname = f"{name} (transfer)" if fmt == "transfer" else name
        return Response(text_.encode("utf-8"), media_type=media, headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(fname)}.{ext}",
            "X-Undertone-Missing": str(len(missing)), "Cache-Control": "no-store"})

    routes = [
        Route("/", index),
        Route("/sw.js", sw),
        Route("/manifest.webmanifest", manifest),
        Route("/callback", callback),
        Route("/api/session", session_info),
        Route("/api/pair", pair, methods=["POST"]),
        Route("/api/session/logout", logout, methods=["POST"]),
        Route("/api/sessions", sessions_list),
        Route("/api/sessions/{sid}", session_revoke, methods=["DELETE"]),
        Route("/api/lan", lan_info),
        Route("/api/lan/qr.svg", lan_qr),
        Route("/api/lan/rotate", lan_rotate, methods=["POST"]),
        Route("/api/state", state),
        Route("/api/settings", put_settings, methods=["PUT"]),
        Route("/api/spotify/client-id", set_client_id, methods=["POST"]),
        Route("/api/spotify/login", spotify_login, methods=["POST"]),
        Route("/api/spotify/logout", spotify_logout, methods=["POST"]),
        Route("/api/data/delete", delete_data, methods=["POST"]),
        Route("/api/library", library),
        Route("/api/facets", facets),
        Route("/api/tracks/{tid}", track),
        Route("/api/art/{tid}", track_art),
        Route("/api/tracks/{tid}/analysis", track_override, methods=["PUT"]),
        Route("/api/tracks/{tid}/reanalyse", track_reanalyse, methods=["POST"]),
        Route("/api/tracks/{tid}/lyrics", track_lyrics, methods=["POST"]),
        Route("/api/tracks/{tid}/lyrics.lrc", track_lyrics_file),
        Route("/api/providers", provider_list),
        Route("/api/providers/{pid}", provider_put, methods=["PUT"]),
        Route("/api/providers/{pid}/key", provider_delete_key, methods=["DELETE"]),
        Route("/api/providers/{pid}/test", provider_test, methods=["POST"]),
        Route("/api/providers/{pid}/models", provider_models),
        Route("/api/providers-detect", provider_detect),
        Route("/api/analysis/estimate", estimate, methods=["POST"]),
        Route("/api/jobs", job_list),
        Route("/api/jobs", job_start, methods=["POST"]),
        Route("/api/jobs/{jid}/cancel", job_cancel, methods=["POST"]),
        Route("/api/jobs/{jid}/resume", job_resume, methods=["POST"]),
        Route("/api/claude-code/export", claude_export, methods=["POST"]),
        Route("/api/claude-code/import", claude_import, methods=["POST"]),
        Route("/api/build/preview", build_preview, methods=["POST"]),
        Route("/api/build/refine", build_refine, methods=["POST"]),
        Route("/api/playlists", playlists),
        Route("/api/playlists", playlist_create, methods=["POST"]),
        Route("/api/playlists/match", playlist_match, methods=["POST"]),
        Route("/api/playlists/export", playlist_export, methods=["POST"]),
        Route("/api/playlists/{pid}", playlist_delete, methods=["DELETE"]),
        Route("/api/sources", sources_list),
        Route("/api/sources/apple/developer-token", apple_developer_token),
        Route("/api/sources/{sid}", source_put, methods=["PUT"]),
        Route("/api/sources/{sid}/connect", source_connect, methods=["POST"]),
        Route("/api/sources/{sid}/disconnect", source_disconnect, methods=["POST"]),
        Route("/api/sources/{sid}/import", source_import, methods=["POST"]),
        Route("/api/local/check", local_folder_check, methods=["POST"]),
        Route("/api/local/suggest", local_folder_suggest),
        Route("/callback/{sid}", source_callback),
        Route("/connect/apple", apple_connect_page),
        Mount("/static/v", app=PathVersionedStatic(directory=STATIC, version=static_version)),
        Mount("/static", app=VersionedStatic(directory=STATIC, version=static_version), name="static"),
    ]
    app = Starlette(routes=routes, middleware=[Middleware(Guard, security=sec)])
    app.state.security = sec
    app.state.static_version = static_version
    app.state.redirect_for = redirect_for
    app.state.jobs = mgr
    return app


def _callback_page(ok: bool, detail: str, service: str = "Spotify") -> str:
    import html
    service = html.escape(service)
    title = f"Signed in to {service}" if ok else f"{service} sign-in failed"
    msg = (f"Signed in as {html.escape(detail)}. You can close this tab and return to Undertone."
           if ok else f"{html.escape(detail)}. Go back to Undertone and try again.")
    return (f"<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' "
            f"content='width=device-width,initial-scale=1'><title>{title}</title>"
            f"<link rel='stylesheet' href='/static/css/app.css'></head><body class='callback'>"
            f"<main class='callback-card'><h1>{title}</h1><p>{msg}</p>"
            f"<p><a class='btn btn-primary' href='/#/'>Back to Undertone</a></p></main></body></html>")
