"""Music source interface (like AI providers): read a library, create playlists, match tracks.

Each platform implements a subset, declared in its ``SourceSpec``:

- ``library``: import liked/loved/saved songs into the local library;
- ``create``: create a playlist and add tracks in the user's account;
- ``cover``: upload a playlist cover image;
- ``search``: find a given song on this platform (cross-platform matching);
- ``export``: write a playlist file (local folder: M3U8).

Secrets (OAuth tokens, client secrets, API keys, Apple keys) never leave this
process: tokens live in ``<data>/tokens/<source>.json`` (0600), other secrets in
the keystore bound to the URL they are used with. Status dicts carry no secrets.
"""
from __future__ import annotations

import base64
import hashlib
import os
import secrets
import threading
import time
import urllib.parse
from dataclasses import dataclass, field

from undertone import config, net


class SourceError(Exception):
    def __init__(self, message, status=None, code="source", oauth_error=None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.oauth_error = oauth_error


class NotConnected(SourceError):
    def __init__(self, message="not connected", status=None):
        super().__init__(message, status, "not_connected")


@dataclass
class SourceSpec:
    id: str
    label: str
    auth: str                      # oauth | api_key | folder | apple | file | none | unsupported
    library: bool = False
    create: bool = False
    cover: bool = False
    search: bool = False
    export: bool = False
    feature_flag: bool = False     # off unless the owner enables it in settings
    docs_url: str = ""
    note: str = ""                 # short English note shown in the UI / docs
    unsupported_reason: str = ""
    file_import: bool = False      # songs can also be imported from a transfer-tool CSV/TXT export

    def public(self) -> dict:
        return {k: getattr(self, k) for k in ("id", "label", "auth", "library", "create", "cover", "search",
                                               "export", "feature_flag", "docs_url", "note", "unsupported_reason",
                                               "file_import")}


def settings_for(sid: str) -> dict:
    return dict((config.load_settings().get("sources") or {}).get(sid) or {})


def save_settings_for(sid: str, patch: dict):
    config.update_settings({"sources": {sid: patch}})


def pkce_pair():
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(48)).rstrip(b"=").decode()
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def iso_duration_ms(s: str | None) -> int | None:
    """ISO-8601 durations like PT3M5S / PT1H2M / P0D -> milliseconds."""
    import re
    if not s:
        return None
    m = re.fullmatch(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?)?", s)
    if not m:
        return None
    d, h, mi, se = (float(x) if x else 0.0 for x in m.groups())
    return int(((d * 24 + h) * 60 + mi) * 60000 + se * 1000)


class MusicSource:
    spec: SourceSpec

    def __init__(self, redirect_uri: str = "", sleep=time.sleep):
        self.redirect_uri = redirect_uri
        self.sleep = sleep
        self.settings = settings_for(self.spec.id)

    # --------------------------------------------------------------- status
    def connected(self) -> bool:
        return False

    def status(self) -> dict:
        return {"connected": self.connected()}

    def configured(self) -> bool:
        """Has the user entered what's needed to start connecting (client id, key, folder...)?"""
        return True

    # ------------------------------------------------------------ operations
    def sync(self, con, full: bool = False, progress=None, cancel=None) -> dict:
        raise SourceError(f"{self.spec.label} can't be used as a library source")

    def find(self, track: dict) -> str | None:
        return None

    def create_playlist(self, name: str, target_ids: list[str], description: str = "", public: bool = False,
                        cover_jpeg_b64: str | None = None) -> dict:
        raise SourceError(f"{self.spec.label} can't create playlists")

    def disconnect(self):
        pass

    def forget_credentials(self):
        pass

    def quota_estimate(self, n_tracks: int, n_search: int) -> dict | None:
        return None

    # ------------------------------------------------------------ cover art
    ART_BATCH = 50

    def fetch_art(self, rows: list) -> dict:
        """Cover art for library rows (id, source_id, path) of this platform: {track id: (big, small)}.
        Used by the backfill job for songs synced before covers were captured."""
        return {}


# ----------------------------------------------------------------- OAuth/PKCE
_REFRESH_LOCKS: dict[str, threading.Lock] = {}


class OAuthSource(MusicSource):
    AUTH_URL = ""
    TOKEN_URL = ""
    REVOKE_URL = ""          # where supported (Google)
    SCOPES = ""
    EXTRA_AUTH: dict = {}

    def _token_path(self):
        d = config.data_dir() / "tokens"
        d.mkdir(parents=True, exist_ok=True)
        if os.name == "posix":
            try:
                os.chmod(d, 0o700)
            except OSError:
                pass
        return d / f"{self.spec.id}.json"

    def _load_token(self) -> dict | None:
        return config.load_json(self._token_path())

    def _save_token(self, tok: dict):
        tok = dict(tok)
        tok["expires_at"] = time.time() + float(tok.get("expires_in") or 3600) - 60
        config.save_json(self._token_path(), tok, private=True)

    def client_id(self) -> str:
        return (self.settings.get("client_id") or "").strip()

    def client_secret(self) -> str | None:
        from undertone import keystore
        return keystore.get_key(f"source:{self.spec.id}", self.TOKEN_URL)

    def configured(self) -> bool:
        return bool(self.client_id())

    def connected(self) -> bool:
        return bool(self._load_token())

    def disconnect(self):
        tok = self._load_token() or {}
        if self.REVOKE_URL and (tok.get("refresh_token") or tok.get("access_token")):
            try:  # best effort: tell the platform to drop the grant too
                net.request("POST", self.REVOKE_URL, form={"token": tok.get("refresh_token") or tok["access_token"]},
                            timeout=10, follow_redirects=False, max_bytes=64 * 1024)
            except Exception:
                pass
        try:
            self._token_path().unlink()
        except FileNotFoundError:
            pass

    def forget_credentials(self):
        """Also forget the app credentials (client id and secret) the user entered."""
        from undertone import keystore
        keystore.delete_key(f"source:{self.spec.id}")
        save_settings_for(self.spec.id, {"client_id": ""})

    def granted_scopes(self) -> set[str]:
        return set(((self._load_token() or {}).get("scope") or "").split())

    def auth_url(self, extra_scopes: str = ""):
        if not self.client_id():
            raise SourceError(f"save your {self.spec.label} client ID first", code="not_configured")
        verifier, challenge = pkce_pair()
        state = secrets.token_urlsafe(16)
        params = {"client_id": self.client_id(), "response_type": "code", "redirect_uri": self.redirect_uri,
                  "scope": " ".join(x for x in (self.SCOPES, extra_scopes) if x), "code_challenge": challenge,
                  "code_challenge_method": "S256",
                  "state": state, **self.EXTRA_AUTH}
        return self.AUTH_URL + "?" + urllib.parse.urlencode(params), verifier, state

    def _token_form(self, form: dict) -> dict:
        form = {**form, "client_id": self.client_id()}
        sec = self.client_secret()
        if sec:
            form["client_secret"] = sec
        r = net.request("POST", self.TOKEN_URL, form=form, timeout=20, follow_redirects=False, max_bytes=256 * 1024)
        if r.status != 200:
            try:
                oerr = (r.json() or {}).get("error")
            except ValueError:
                oerr = None
            raise SourceError(f"{self.spec.label} sign-in failed ({r.status})", r.status, "auth_failed",
                              oauth_error=oerr if isinstance(oerr, str) else None)
        return r.json() or {}

    def exchange(self, code: str, verifier: str):
        tok = self._token_form({"grant_type": "authorization_code", "code": code, "code_verifier": verifier,
                                "redirect_uri": self.redirect_uri})
        if not tok.get("access_token"):
            raise SourceError(f"{self.spec.label} sign-in returned no token", code="auth_failed")
        self._save_token(tok)
        return tok

    def access_token(self) -> str:
        tok = self._load_token()
        if not tok:
            raise NotConnected(f"connect {self.spec.label} first")
        if time.time() < tok.get("expires_at", 0):
            return tok["access_token"]
        with _REFRESH_LOCKS.setdefault(self.spec.id, threading.Lock()):  # one refresh at a time
            tok = self._load_token() or {}
            if time.time() < tok.get("expires_at", 0):
                return tok["access_token"]  # another thread refreshed it meanwhile
            if not tok.get("refresh_token"):
                raise NotConnected(f"{self.spec.label} session expired; connect again")
            try:
                new = self._token_form({"grant_type": "refresh_token", "refresh_token": tok["refresh_token"]})
            except SourceError as e:
                if e.oauth_error == "invalid_grant":  # revoked or expired grant: the token is useless now
                    try:
                        self._token_path().unlink()
                    except FileNotFoundError:
                        pass
                    raise NotConnected(f"{self.spec.label} access was revoked; connect again", e.status)
                raise  # e.g. a wrong client secret: keep the token so fixing the secret is enough
            new.setdefault("refresh_token", tok["refresh_token"])
            new.setdefault("scope", tok.get("scope", ""))
            self._save_token(new)
            return self._load_token()["access_token"]

    def api(self, method: str, url: str, *, params: dict | None = None, json_body=None, headers=None,
            ok=(200, 201, 204), on_attempt=None):
        """Authenticated call with retries on 429/5xx and one token refresh on 401."""
        if params:
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
        r = None
        for attempt in range(5):
            h = {"Authorization": f"Bearer {self.access_token()}", **(headers or {})}
            if on_attempt:
                on_attempt()  # quota bookkeeping counts every attempt, including retries and failures
            r = net.request(method, url, headers=h, json_body=json_body, timeout=30, follow_redirects=False,
                            max_bytes=16 * 1024 * 1024)
            if r.status == 401 and attempt == 0:
                tok = self._load_token() or {}
                tok["expires_at"] = 0
                config.save_json(self._token_path(), tok, private=True)
                continue
            if r.status == 429 or r.status >= 500 or r.status == 0:
                try:
                    wait = float(r.header("retry-after", 2 ** attempt))
                except ValueError:
                    wait = 2 ** attempt
                self.sleep(min(max(wait, 0.5), 30))
                continue
            break
        if r.status not in ok:
            self.raise_for(r)
        try:
            return r.json()
        except ValueError:
            return None

    def raise_for(self, r):
        raise SourceError(f"{self.spec.label} returned an error ({r.status})", r.status)
