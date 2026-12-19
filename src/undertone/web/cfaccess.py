"""Cloudflare Access JWT verification for hosted mode (no third-party crypto needed).

Cloudflare Access puts a signed JWT in the ``Cf-Access-Jwt-Assertion`` header of
every request it lets through. We verify it ourselves (never trusting
``Cf-Access-Authenticated-User-Email``):

- header ``alg`` must be RS256 (``none``/HS* are rejected), key looked up by ``kid``
  in ``https://<team>/cdn-cgi/access/certs`` (cached, refetched on unknown kid);
- RSASSA-PKCS1-v1_5 / SHA-256 signature check, keys of at least 2048 bits;
- ``iss`` == ``https://<team>``, ``aud`` contains the Access application's AUD tag,
  ``exp``/``nbf`` with a small leeway, ``email`` in the allow-list.

Any failure, including being unable to fetch the keys, raises AccessDenied
(fail closed).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import threading
import time

from undertone import net

LEEWAY = 60
JWKS_TTL = 3600
REFETCH_MIN_INTERVAL = 30
JWKS_GRACE = 24 * 3600   # keep using the last good keys this long if Cloudflare can't be reached
SHA256_DIGEST_INFO = bytes.fromhex("3031300d060960864801650304020105000420")
_TEAM = re.compile(r"^[a-z0-9-]+\.cloudflareaccess\.com$")


class AccessDenied(Exception):
    pass


def b64url_decode(s: str) -> bytes:
    if not isinstance(s, str) or not re.fullmatch(r"[A-Za-z0-9_-]*", s):
        raise AccessDenied("malformed token")
    try:
        return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
    except (ValueError, TypeError):  # binascii.Error, e.g. a length of 1 mod 4
        raise AccessDenied("malformed token")


def b64url_int(s: str) -> int:
    return int.from_bytes(b64url_decode(s), "big")


def rs256_verify(signing_input: bytes, signature: bytes, n: int, e: int) -> bool:
    """RSASSA-PKCS1-v1_5 verification with SHA-256 (RFC 8017 section 8.2.2)."""
    k = (n.bit_length() + 7) // 8
    if k < 256 or len(signature) != k:
        return False
    s = int.from_bytes(signature, "big")
    if s >= n:
        return False
    em = pow(s, e, n).to_bytes(k, "big")
    t = SHA256_DIGEST_INFO + hashlib.sha256(signing_input).digest()
    expected = b"\x00\x01" + b"\xff" * (k - len(t) - 3) + b"\x00" + t
    return hmac.compare_digest(em, expected)


def normalise_team(team: str) -> str:
    team = (team or "").strip().lower()
    team = re.sub(r"^https?://", "", team).rstrip("/")
    if team and "." not in team:
        team = f"{team}.cloudflareaccess.com"
    return team


class CloudflareAccess:
    def __init__(self, team_domain: str, audience: str, allowed_emails, now=time.time):
        self.team = normalise_team(team_domain)
        if not _TEAM.match(self.team):
            raise ValueError("Cloudflare Access team domain must look like <team>.cloudflareaccess.com")
        self.issuer = f"https://{self.team}"
        self.certs_url = f"{self.issuer}/cdn-cgi/access/certs"
        self.audience = (audience or "").strip()
        self.allowed = {e.strip().lower() for e in allowed_emails or [] if e and e.strip()}
        if not self.audience or not self.allowed:
            raise ValueError("Cloudflare Access needs an application AUD tag and at least one allowed email")
        self.now = now
        self._keys: dict[str, tuple[int, int]] = {}
        self._fetched_at = -1e18
        self._good_at = -1e18
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ keys
    def _download_keys(self) -> dict:
        r = net.request("GET", self.certs_url, timeout=10, follow_redirects=False, max_bytes=256 * 1024)
        if r.status != 200:
            raise AccessDenied(f"could not fetch Cloudflare Access keys ({r.status})")
        try:
            data = r.json() or {}
            keys = {}
            for jwk in data.get("keys", []):
                if jwk.get("kty") == "RSA" and jwk.get("kid") and jwk.get("alg", "RS256") == "RS256":
                    n, e = b64url_int(jwk["n"]), b64url_int(jwk["e"])
                    if n.bit_length() >= 2048 and e >= 3 and e % 2 == 1 and e < n:
                        keys[jwk["kid"]] = (n, e)
        except (ValueError, KeyError, TypeError, AccessDenied):
            raise AccessDenied("could not parse Cloudflare Access keys")
        if not keys:
            raise AccessDenied("Cloudflare Access returned no usable RSA keys")
        return keys

    def _key(self, kid: str) -> tuple[int, int]:
        now = self.now()
        with self._lock:
            age = now - self._fetched_at
            need = age > JWKS_TTL or (kid not in self._keys and age > REFETCH_MIN_INTERVAL)
            if need:
                self._fetched_at = now  # throttle concurrent refetches while we download
        if need:
            try:
                keys = self._download_keys()  # network outside the lock
                with self._lock:
                    self._keys, self._good_at = keys, now
            except AccessDenied:
                with self._lock:
                    if not self._keys or now - self._good_at > JWKS_GRACE:
                        self._keys = {}
                        raise
                    # Cloudflare unreachable: keep the last good keys for a grace period.
        with self._lock:
            if kid not in self._keys:
                raise AccessDenied("token signed with an unknown key")
            return self._keys[kid]

    # ---------------------------------------------------------------- verify
    def verify(self, token: str | None) -> dict:
        if not token:
            raise AccessDenied("missing Cloudflare Access token")
        parts = token.split(".")
        if len(parts) != 3:
            raise AccessDenied("malformed token")
        try:
            header = json.loads(b64url_decode(parts[0]))
            claims = json.loads(b64url_decode(parts[1]))
        except (ValueError, UnicodeDecodeError):
            raise AccessDenied("malformed token")
        if not isinstance(header, dict) or not isinstance(claims, dict):
            raise AccessDenied("malformed token")
        if header.get("alg") != "RS256":
            raise AccessDenied("unexpected token algorithm")
        n, e = self._key(str(header.get("kid", "")))
        if not rs256_verify(f"{parts[0]}.{parts[1]}".encode(), b64url_decode(parts[2]), n, e):
            raise AccessDenied("bad token signature")
        now = self.now()
        exp = claims.get("exp")
        if not isinstance(exp, (int, float)) or now > exp + LEEWAY:
            raise AccessDenied("token expired")
        nbf = claims.get("nbf")
        if isinstance(nbf, (int, float)) and now < nbf - LEEWAY:
            raise AccessDenied("token not yet valid")
        if claims.get("iss") != self.issuer:
            raise AccessDenied("wrong token issuer")
        aud = claims.get("aud")
        auds = aud if isinstance(aud, list) else [aud]
        if self.audience not in auds:
            raise AccessDenied("token is for another application")
        email = str(claims.get("email") or "").strip().lower()
        if not email or email not in self.allowed:
            raise AccessDenied("this account is not allowed")
        return claims
