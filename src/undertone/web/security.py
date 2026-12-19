"""Sessions, LAN pairing, CSRF and security headers for the web app.

Threat model: the server holds the user's Spotify token and AI keys. It must
not be usable by (a) other websites open in the same browser (CSRF / DNS
rebinding), or (b) other devices on the LAN unless they paired with the code
shown on the desktop.

- Host header allowlist (blocks DNS rebinding).
- Session cookie: random 256-bit token, HttpOnly, SameSite=Strict (Secure on HTTPS).
  Only a hash is stored. Loopback browsers get one automatically; LAN devices
  must pair.
- CSRF: double-submit token (``ml_csrf`` cookie must equal the ``X-CSRF-Token``
  header) plus an Origin check on every state-changing request.
- Pairing: 8-character code from an unambiguous alphabet, rate-limited per IP,
  rotated after too many failures.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import secrets
import threading
import time

from undertone import config

SESSION_COOKIE = "ml_session"
CSRF_COOKIE = "ml_csrf"
CSRF_HEADER = "x-csrf-token"
SESSION_TTL = 30 * 24 * 3600
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"

CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; "
       "font-src 'self'; connect-src 'self'; manifest-src 'self'; worker-src 'self'; object-src 'none'; "
       "base-uri 'none'; form-action 'self'; frame-ancestors 'none'")

SECURITY_HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
}


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def is_loopback(host: str | None) -> bool:
    if not host:
        return False
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host == "localhost"


def new_pair_code() -> str:
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))


def normalise_code(code: str) -> str:
    return "".join(ch for ch in (code or "").upper() if ch.isalnum())


MAX_SESSIONS = {"local": 8, "paired": 20, "hosted": 8}  # oldest beyond this are dropped
CODE_TTL = 300            # pairing codes expire after 5 minutes and work once
FAIL_WINDOW = 600
MAX_FAIL_IPS = 1024


class Security:
    def __init__(self, lan: bool, allowed_hosts: set[str], https: bool = False, hosted: dict | None = None,
                 access=None, launch_token: str | None = None):
        self.lan = lan
        self.https = https or bool(hosted)  # hosted mode is always behind TLS
        self.hosted = hosted                 # validated hosted config, or None
        self.access = access                 # CloudflareAccess verifier (hosted mode)
        # __Host- prefix (Secure, Path=/, no Domain) whenever we're on https
        self.session_cookie = f"__Host-{SESSION_COOKIE}" if self.https else SESSION_COOKIE
        self.proxies = []
        if hosted:
            from undertone.web.hosted import proxy_networks
            self.proxies = proxy_networks(hosted)
        self.allowed_hosts = {h.lower() for h in allowed_hosts}
        # One-time-per-process launch token: the desktop browser gets a session only by opening the
        # URL that `undertone web` prints/opens (Jupyter-style), never just for being on loopback.
        self.launch_token = launch_token or secrets.token_urlsafe(24)
        self.pair_code = None
        self.code_issued = 0.0
        self._lock = threading.Lock()
        self._fails: dict[str, list[float]] = {}
        self._global_fails = 0
        self._sessions: dict[str, dict] = {}
        self._load()
        if lan:
            self.rotate_code()

    # ------------------------------------------------------------- sessions
    def _path(self):
        return config.data_dir() / "sessions.json"

    def _load(self):
        data = config.load_json(self._path(), {}) or {}
        now = time.time()
        self._sessions = {h: s for h, s in data.items() if isinstance(s, dict) and s.get("expires", 0) > now}

    def _save(self):
        now = time.time()
        live = {h: s for h, s in self._sessions.items() if s.get("expires", 0) > now}  # drop expired
        keep = {}
        for kind in {s.get("kind") for s in live.values()}:  # cap per kind, newest first
            mine = sorted(((h, s) for h, s in live.items() if s.get("kind") == kind),
                          key=lambda kv: kv[1].get("created", 0), reverse=True)
            keep.update(mine[:MAX_SESSIONS.get(kind, 8)])
        self._sessions = keep
        config.save_json(self._path(), self._sessions, private=True)

    def check_launch_token(self, token: str | None) -> bool:
        return bool(token) and hmac.compare_digest(str(token), self.launch_token)

    def create_session(self, kind: str, client: str, email: str | None = None) -> tuple[str, str]:
        token = secrets.token_urlsafe(32)
        csrf = secrets.token_urlsafe(24)
        with self._lock:
            self._sessions[_hash(token)] = {"kind": kind, "client": client, "csrf": _hash(csrf), "email": email,
                                            "created": time.time(), "expires": time.time() + SESSION_TTL}
            self._save()
        return token, csrf

    def session(self, token: str | None) -> dict | None:
        if not token:
            return None
        s = self._sessions.get(_hash(token))
        if not s or s.get("expires", 0) < time.time():
            return None
        return s

    def check_csrf(self, token: str | None, csrf_cookie: str | None, csrf_header: str | None) -> bool:
        s = self.session(token)
        if not s or not csrf_cookie or not csrf_header:
            return False
        if not hmac.compare_digest(csrf_cookie, csrf_header):
            return False
        return hmac.compare_digest(_hash(csrf_header), s["csrf"])

    def logout(self, token: str | None) -> bool:
        if not token:
            return False
        with self._lock:
            gone = self._sessions.pop(_hash(token), None) is not None
            self._save()
        return gone

    def list_sessions(self, current_token: str | None = None) -> list[dict]:
        cur = _hash(current_token) if current_token else None
        return [{"id": h[:12], "kind": s["kind"], "client": s.get("client"), "email": s.get("email"),
                 "created": s.get("created"), "expires": s.get("expires"), "current": h == cur}
                for h, s in sorted(self._sessions.items(), key=lambda kv: kv[1].get("created", 0))]

    def revoke(self, session_id: str) -> bool:
        if not session_id or len(session_id) < 8:
            return False
        with self._lock:
            hits = [h for h in self._sessions if h.startswith(session_id)]
            if len(hits) != 1:
                return False
            del self._sessions[hits[0]]
            self._save()
        return True

    def revoke_all(self, keep_kind: str | None = "local"):
        with self._lock:
            self._sessions = {h: s for h, s in self._sessions.items() if keep_kind and s["kind"] == keep_kind}
            self._save()

    def device_count(self) -> int:
        return sum(1 for s in self._sessions.values() if s["kind"] == "paired")

    # --------------------------------------------------------------- pairing
    def current_code(self) -> str | None:
        """The live pairing code; expired codes are replaced automatically."""
        if not self.lan:
            return None
        with self._lock:
            if not self.pair_code or time.time() - self.code_issued > CODE_TTL:
                self._new_code()
            return self.pair_code

    def code_expires(self) -> float:
        return self.code_issued + CODE_TTL

    def _new_code(self):
        self.pair_code = new_pair_code()
        self.code_issued = time.time()

    def _prune_fails(self, now):
        for ip in [ip for ip, ts in self._fails.items() if not ts or now - ts[-1] > FAIL_WINDOW]:
            del self._fails[ip]
        if len(self._fails) > MAX_FAIL_IPS:  # bounded: drop the IPs that failed longest ago
            for ip, _ in sorted(self._fails.items(), key=lambda kv: kv[1][-1])[:len(self._fails) - MAX_FAIL_IPS]:
                del self._fails[ip]

    def try_pair(self, ip: str, code: str) -> bool:
        if not self.lan or not self.pair_code:
            return False
        now = time.time()
        with self._lock:
            self._prune_fails(now)
            recent = [t for t in self._fails.get(ip, []) if now - t < FAIL_WINDOW]
            if len(recent) >= 10:  # per-IP only: one guesser can't lock the owner's phone out
                return False
            expired = now - self.code_issued > CODE_TTL
            if not expired and hmac.compare_digest(normalise_code(code), self.pair_code):
                self._new_code()  # single use
                self._fails.pop(ip, None)
                return True
            recent.append(now)
            self._fails[ip] = recent
            self._prune_fails(now)
            self._global_fails += 1
            if self._global_fails >= 50 or expired:  # someone is guessing (or the code aged out): replace it
                self._new_code()
                self._global_fails = 0
            return False

    def rate_limited(self, ip: str) -> bool:
        now = time.time()
        return len([t for t in self._fails.get(ip, []) if now - t < FAIL_WINDOW]) >= 10

    def rotate_code(self) -> str:
        with self._lock:
            self._new_code()
            return self.pair_code

    # ------------------------------------------------------------ host/origin
    def host_ok(self, host_header: str | None) -> bool:
        return bool(host_header) and host_header.lower() in self.allowed_hosts

    def origin_ok(self, origin: str | None, host_header: str | None) -> bool:
        if origin is None:  # same-origin fetches from older browsers may omit it; CSRF token still required
            return True
        if not host_header:
            return False
        # Either scheme: a TLS-terminating proxy (e.g. tailscale serve) forwards https origins over http.
        host = host_header.lower()
        return origin.lower() in (f"http://{host}", f"https://{host}") and host in self.allowed_hosts

    def cookie_kwargs(self) -> dict:
        return {"httponly": True, "samesite": "strict", "secure": self.https, "path": "/", "max_age": SESSION_TTL}
