"""Apple Music through the Apple Music API + MusicKit (behind a feature flag).

Requires a paid **Apple Developer Program** membership:
- a MusicKit private key (.p8), its 10-character Key ID and your 10-character Team ID, used to
  sign a short-lived ES256 *developer token* (needs the optional ``cryptography`` package:
  ``pip install undertone[apple]``);
- a *Music User Token* for your Apple ID, obtained once through MusicKit JS on the
  "Connect Apple Music" page (or pasted).
Library: ``GET /v1/me/library/songs``; ISRCs from the catalog (``/v1/catalog/{sf}/songs?ids=``).
Matching: ``/v1/catalog/{sf}/songs?filter[isrc]=`` then catalog search.
Playlists: ``POST /v1/me/library/playlists`` (library playlists; no custom cover via the API).
"""
from __future__ import annotations

import base64
import json
import time
import urllib.parse

from undertone import art, keystore, match, net
from undertone.sources.base import MusicSource, NotConnected, SourceError, SourceSpec

API = "https://api.music.apple.com"
KEY_ID = "source:apple-key"          # the .p8 private key (keystore, bound to API)
USER_TOKEN_ID = "source:apple-user"  # the Music User Token (keystore, bound to API)

SPEC = SourceSpec(
    "apple", "Apple Music", "apple", library=True, create=True, cover=False, search=True, feature_flag=True,
    docs_url="https://developer.apple.com/documentation/applemusicapi",
    note="Requires an Apple Developer Program membership: Team ID, MusicKit Key ID and .p8 key, plus a Music "
         "User Token from MusicKit JS.")


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def developer_token(team_id: str, key_id: str, p8_pem: str, ttl: int = 12 * 3600, now=None) -> str:
    """ES256 JWT for the Apple Music API (header alg/kid, claims iss/iat/exp <= 6 months)."""
    try:
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
    except ImportError:
        raise SourceError("Apple Music needs the optional 'cryptography' package: pip install undertone[apple]",
                          code="missing_dependency")
    try:
        key = serialization.load_pem_private_key(p8_pem.encode(), password=None)
    except (ValueError, TypeError):
        raise SourceError("the .p8 key could not be read; paste the whole file including the BEGIN/END lines",
                          code="bad_key")
    if not isinstance(key, ec.EllipticCurvePrivateKey) or key.curve.name != "secp256r1":
        raise SourceError("the .p8 key must be a MusicKit (P-256) key", code="bad_key")
    iat = int(now if now is not None else time.time())
    header = {"alg": "ES256", "kid": key_id}
    claims = {"iss": team_id, "iat": iat, "exp": iat + min(ttl, 15_777_000)}
    signing_input = f"{_b64(json.dumps(header, separators=(',', ':')).encode())}." \
                    f"{_b64(json.dumps(claims, separators=(',', ':')).encode())}"
    r, s = decode_dss_signature(key.sign(signing_input.encode(), ec.ECDSA(hashes.SHA256())))
    return f"{signing_input}.{_b64(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}"


class AppleSource(MusicSource):
    spec = SPEC

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._dev = None

    def enabled(self) -> bool:
        return bool(self.settings.get("enabled"))

    def configured(self) -> bool:
        return bool(self.enabled() and self.settings.get("team_id") and self.settings.get("key_id")
                    and keystore.has_key(KEY_ID, API))

    def connected(self) -> bool:
        return self.configured() and keystore.has_key(USER_TOKEN_ID, API)

    def status(self) -> dict:
        return {"connected": self.connected(), "enabled": self.enabled(), "configured": self.configured(),
                "storefront": self.settings.get("storefront")}

    def disconnect(self):
        keystore.delete_key(USER_TOKEN_ID)

    def forget_credentials(self):
        from undertone.sources.base import save_settings_for
        keystore.delete_key(KEY_ID)
        save_settings_for("apple", {"team_id": "", "key_id": "", "storefront": ""})

    def dev_token(self) -> str:
        if not self.configured():
            raise NotConnected("enable Apple Music and save your Team ID, Key ID and .p8 key first")
        if not self._dev or self._dev[1] < time.time() + 300:
            tok = developer_token(self.settings["team_id"], self.settings["key_id"], keystore.get_key(KEY_ID, API))
            self._dev = (tok, time.time() + 12 * 3600)
        return self._dev[0]

    def _headers(self, user=True) -> dict:
        h = {"Authorization": f"Bearer {self.dev_token()}"}
        if user:
            ut = keystore.get_key(USER_TOKEN_ID, API)
            if not ut:
                raise NotConnected("connect Apple Music (Music User Token) first")
            h["Music-User-Token"] = ut
        return h

    def _call(self, method, path, params=None, json_body=None, user=True, ok=(200, 201, 202, 204)):
        url = path if path.startswith("http") else f"{API}{path}"
        if params:
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
        for attempt in range(4):
            r = net.request(method, url, headers=self._headers(user), json_body=json_body, timeout=30,
                            follow_redirects=False)
            if r.status == 429 or r.status >= 500 or r.status == 0:
                self.sleep(min(2 ** attempt, 20))
                continue
            break
        if r.status == 401 or r.status == 403:
            raise NotConnected("Apple Music rejected the tokens; reconnect (the Music User Token may have expired)",
                               r.status)
        if r.status not in ok:
            raise SourceError(f"Apple Music returned an error ({r.status})", r.status)
        try:
            return r.json() or {}
        except ValueError:
            return {}

    def storefront(self) -> str:
        sf = self.settings.get("storefront")
        if sf:
            return sf
        data = self._call("GET", "/v1/me/storefront")
        sf = ((data.get("data") or [{}])[0]).get("id") or "us"
        from undertone.sources.base import save_settings_for
        save_settings_for("apple", {"storefront": sf})
        self.settings["storefront"] = sf
        return sf

    # ------------------------------------------------------------- library
    def sync(self, con, full=False, progress=None, cancel=None):
        from undertone import storage
        known = {r["id"] for r in con.execute("SELECT id FROM tracks WHERE source='apple' AND liked=1")}
        sf = self.storefront()
        path, seen, new, rows = "/v1/me/library/songs?limit=100", set(), 0, []
        while path:
            if cancel and cancel.is_set():
                break
            page = self._call("GET", path)
            rows += page.get("data", [])
            path = page.get("next")
            if path and not str(path).startswith("/v1/"):
                path = None  # only follow paging paths on the Apple Music API
            if progress:
                progress(len(rows), page.get("meta", {}).get("total") or len(rows))
        catalog_ids = [((s.get("attributes") or {}).get("playParams") or {}).get("catalogId") for s in rows]
        isrc_by_cat = {}
        cat_list = [c for c in catalog_ids if c]
        for i in range(0, len(cat_list), 300):
            data = self._call("GET", f"/v1/catalog/{sf}/songs", params={"ids": ",".join(cat_list[i:i + 300])}, user=False)
            for c in data.get("data", []):
                isrc_by_cat[c["id"]] = ((c.get("attributes") or {}).get("isrc"), (c.get("attributes") or {}).get("url"))
        for s, cat in zip(rows, catalog_ids):
            at = s.get("attributes") or {}
            isrc, url = isrc_by_cat.get(cat, (None, None))
            tid = storage.upsert_source_track(con, "apple", s["id"], title=at.get("name", ""),
                                              artists=[at.get("artistName", "")], album=at.get("albumName", ""),
                                              duration_ms=at.get("durationInMillis"), isrc=isrc, url=url,
                                              added_at=at.get("dateAdded"), art=art.apple_art(at.get("artwork")))
            new += tid not in known
            seen.add(tid)
        gone = storage.unlike_missing(con, "apple", seen) if (full and not (cancel and cancel.is_set())) else 0
        con.commit()
        return {"new": new, "unliked": gone, "source_songs": len(seen)}

    ART_BATCH = 100

    def fetch_art(self, rows):
        """Library songs by id: attributes.artwork (a {w}x{h} template URL)."""
        ids = {r["source_id"]: r["id"] for r in rows if r["source_id"]}
        if not ids:
            return {}
        data = self._call("GET", "/v1/me/library/songs", params={"ids": ",".join(ids)})
        out = {}
        for s in data.get("data", []) or []:
            if s.get("id") in ids:
                big, small = art.apple_art((s.get("attributes") or {}).get("artwork"))
                if big:
                    out[ids[s["id"]]] = (big, small)
        return out

    # ------------------------------------------------------------ matching
    def find(self, track: dict) -> str | None:
        sf = self.storefront()
        cands = []
        if track.get("isrc"):
            data = self._call("GET", f"/v1/catalog/{sf}/songs", params={"filter[isrc]": track["isrc"]}, user=False)
            cands = data.get("data", [])
        if not cands:
            term = f"{match.clean_artist((track.get('artists') or [''])[0])} {match.full_clean_title(track.get('title') or '')}"
            data = self._call("GET", f"/v1/catalog/{sf}/search", params={"term": term, "types": "songs", "limit": 5},
                              user=False)
            cands = (((data.get("results") or {}).get("songs") or {}).get("data")) or []
        norm = [{"id": c["id"], "title": (c.get("attributes") or {}).get("name"),
                 "artists": [(c.get("attributes") or {}).get("artistName", "")],
                 "duration_ms": (c.get("attributes") or {}).get("durationInMillis"),
                 "isrc": (c.get("attributes") or {}).get("isrc")} for c in cands]
        hit = match.best(track, norm)
        return f"songs:{hit['id']}" if hit else None

    def create_playlist(self, name, target_ids, description="", public=False, cover_jpeg_b64=None):
        data = []
        for t in target_ids:  # "songs:<catalog id>" from matching, or a library id (i.xxx) from your own library
            kind, _, ident = t.partition(":") if t.startswith("songs:") else ("library-songs", "", t)
            data.append({"id": ident, "type": kind})
        body = {"attributes": {"name": name[:100], "description": (description or "")[:300]},
                "relationships": {"tracks": {"data": data}}}
        pl = self._call("POST", "/v1/me/library/playlists", json_body=body)
        pid = ((pl.get("data") or [{}])[0]).get("id")
        if not pid:
            raise SourceError("Apple Music didn't return the new playlist")
        return {"id": pid, "url": "https://music.apple.com/library/playlists", "tracks_added": len(data),
                "public": False, "cover_set": False,
                "warning": "The playlist is in your Apple Music library; it can take a moment to appear."}
