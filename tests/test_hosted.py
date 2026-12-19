"""Hosted mode: Cloudflare Access JWT verification (fake keys) and config validation."""
import base64
import hashlib
import json
import secrets
import time

import pytest
from starlette.testclient import TestClient

from undertone.web import cfaccess, hosted
from undertone.web.app import create_app
from undertone.web.cfaccess import AccessDenied, CloudflareAccess

TEAM = "myteam.cloudflareaccess.com"
AUD = "a" * 64
EMAIL = "owner@example.com"
BASE = "https://music.example.com"


# ------------------------------------------------------------ test RSA keys
def _probable_prime(bits):
    while True:
        n = secrets.randbits(bits) | (1 << (bits - 1)) | 1
        if all(n % p for p in (3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37)) and _miller_rabin(n):
            return n


def _miller_rabin(n, rounds=24):
    d, r = n - 1, 0
    while d % 2 == 0:
        d //= 2
        r += 1
    for _ in range(rounds):
        x = pow(secrets.randbelow(n - 3) + 2, d, n)
        if x in (1, n - 1):
            continue
        for _ in range(r - 1):
            x = pow(x, 2, n)
            if x == n - 1:
                break
        else:
            return False
    return True


def make_key(bits=2048):
    e = 65537
    while True:
        p, q = _probable_prime(bits // 2), _probable_prime(bits // 2)
        phi = (p - 1) * (q - 1)
        if p != q and phi % e:
            n = p * q
            if n.bit_length() == bits:
                return {"n": n, "e": e, "d": pow(e, -1, phi)}


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def int_b64(i: int) -> str:
    return b64(i.to_bytes((i.bit_length() + 7) // 8, "big"))


def sign(key, claims, kid="k1", alg="RS256", header_extra=None):
    header = {"alg": alg, "kid": kid, "typ": "JWT", **(header_extra or {})}
    signing_input = f"{b64(json.dumps(header).encode())}.{b64(json.dumps(claims).encode())}"
    k = (key["n"].bit_length() + 7) // 8
    t = cfaccess.SHA256_DIGEST_INFO + hashlib.sha256(signing_input.encode()).digest()
    em = b"\x00\x01" + b"\xff" * (k - len(t) - 3) + b"\x00" + t
    sig = pow(int.from_bytes(em, "big"), key["d"], key["n"]).to_bytes(k, "big")
    return f"{signing_input}.{b64(sig)}"


def jwks(*pairs):
    return {"keys": [{"kty": "RSA", "alg": "RS256", "kid": kid, "n": int_b64(k["n"]), "e": int_b64(k["e"])}
                     for kid, k in pairs]}


@pytest.fixture(scope="session")
def key():
    return make_key()


@pytest.fixture(scope="session")
def other_key():
    return make_key()


def claims(**over):
    now = int(time.time())
    c = {"aud": [AUD], "email": EMAIL, "exp": now + 600, "iat": now, "nbf": now - 5,
         "iss": f"https://{TEAM}", "type": "app", "sub": "abc"}
    c.update(over)
    return {k: v for k, v in c.items() if v is not None}


@pytest.fixture
def certs(http, key):
    http.add("GET", f"{TEAM}/cdn-cgi/access/certs", jwks(("k1", key)))
    return http


# --------------------------------------------------------------- verifier
def test_valid_token(certs, key):
    v = CloudflareAccess(TEAM, AUD, [EMAIL.upper()])
    assert v.verify(sign(key, claims()))["email"] == EMAIL
    assert certs.calls[0]["url"] == f"https://{TEAM}/cdn-cgi/access/certs"
    v.verify(sign(key, claims(aud=AUD)))  # aud may be a plain string
    assert len(certs.calls) == 1  # keys are cached


@pytest.mark.parametrize("over,msg", [
    ({"aud": ["someone-else"]}, "another application"),
    ({"iss": "https://evil.cloudflareaccess.com"}, "issuer"),
    ({"exp": int(time.time()) - 3600}, "expired"),
    ({"exp": None}, "expired"),
    ({"nbf": int(time.time()) + 3600}, "not yet valid"),
    ({"email": "intruder@example.com"}, "not allowed"),
    ({"email": None}, "not allowed"),
])
def test_claim_checks(certs, key, over, msg):
    v = CloudflareAccess(TEAM, AUD, [EMAIL])
    with pytest.raises(AccessDenied, match=msg):
        v.verify(sign(key, claims(**over)))


def test_signature_and_algorithm_attacks(certs, key, other_key):
    v = CloudflareAccess(TEAM, AUD, [EMAIL])
    good = sign(key, claims())
    h, p, s = good.split(".")
    forged_payload = b64(json.dumps(claims(email=EMAIL, sub="other")).encode())
    with pytest.raises(AccessDenied, match="signature"):
        v.verify(f"{h}.{forged_payload}.{s}")
    with pytest.raises(AccessDenied, match="signature"):
        v.verify(sign(other_key, claims()))  # right kid, wrong key
    none_header = b64(json.dumps({"alg": "none", "kid": "k1"}).encode())
    with pytest.raises(AccessDenied, match="algorithm"):
        v.verify(f"{none_header}.{p}.")
    with pytest.raises(AccessDenied, match="algorithm"):
        v.verify(sign(key, claims(), alg="HS256"))
    for junk in (None, "", "a.b", "a.b.c.d", "!!.@@.##", good.replace(".", "x", 1)):
        with pytest.raises(AccessDenied):
            v.verify(junk)


def test_unknown_kid_refetches_then_fails_closed(http, key, other_key):
    http.add("GET", "/cdn-cgi/access/certs", jwks(("k1", key)), jwks(("k1", key), ("k2", other_key)))
    clock = [1_000_000.0]
    v = CloudflareAccess(TEAM, AUD, [EMAIL], now=lambda: clock[0])
    c = claims(exp=int(clock[0]) + 600, nbf=None, iat=None)
    v.verify(sign(key, c))
    clock[0] += cfaccess.REFETCH_MIN_INTERVAL + 1
    assert v.verify(sign(other_key, c, kid="k2"))  # key rotation picked up
    with pytest.raises(AccessDenied, match="unknown key"):
        v.verify(sign(other_key, c, kid="k9"))  # refetch throttled -> unknown


def test_key_fetch_failure_fails_closed(http, key):
    http.add("GET", "/cdn-cgi/access/certs", (503, {"error": "down"}))
    v = CloudflareAccess(TEAM, AUD, [EMAIL])
    with pytest.raises(AccessDenied, match="could not fetch"):
        v.verify(sign(key, claims()))


def test_small_rsa_keys_are_rejected(http):
    small = make_key(1024)
    http.add("GET", "/cdn-cgi/access/certs", jwks(("k1", small)))
    with pytest.raises(AccessDenied, match="usable|signature"):
        CloudflareAccess(TEAM, AUD, [EMAIL]).verify(sign(small, claims()))


# ------------------------------------------------------------------ config
def good_cfg(**over):
    cfg = {"base_url": BASE, "cf_team": "myteam", "cf_aud": AUD, "allowed_emails": [EMAIL],
           "trusted_proxies": ["127.0.0.1"], "hsts": True}
    cfg.update(over)
    return hosted.merged(cfg)


def test_config_validation():
    assert hosted.validate(good_cfg()) == []
    assert good_cfg()["cf_team"] == TEAM
    bad = {
        "base_url": "http://music.example.com", "cf_team": "evil.example.com", "cf_aud": "short",
        "allowed_emails": ["not-an-email"], "trusted_proxies": ["300.1.1.1"],
    }
    problems = hosted.validate(hosted.merged(bad))
    assert len(problems) == 5
    assert hosted.validate(good_cfg(base_url="https://music.example.com/app"))
    empty = hosted.merged({})
    assert {p.split()[0] for p in hosted.validate(empty)} >= {"base_url", "cf_team", "cf_aud", "allowed_emails"}
    with pytest.raises(ValueError, match="not configured"):
        create_app(hosted={"base_url": BASE})


def test_cli_refuses_to_start_unconfigured(data_dir, capsys):
    from undertone import cli
    with pytest.raises(SystemExit) as e:
        cli.main(["web", "--hosted", "--no-browser"])
    assert e.value.code == 2
    assert "refusing to start" in capsys.readouterr().err
    with pytest.raises(SystemExit) as e:
        cli.main(["web", "--check", "--save", "--base-url", BASE, "--cf-team", "myteam", "--cf-aud", AUD,
                  "--allow-email", EMAIL])
    assert e.value.code == 0
    from undertone import config
    assert config.load_settings()["hosted"]["base_url"] == BASE


# ---------------------------------------------------------------- web app
@pytest.fixture
def app(demo, certs):
    return create_app(hosted=good_cfg())


def client(app, peer="127.0.0.1", host=BASE):
    return TestClient(app, base_url=host, client=(peer, 40000))


def test_hosted_requires_access_jwt_everywhere(app, key):
    c = client(app)
    for path in ("/", "/static/js/app.js", "/api/state", "/api/session"):
        assert c.get(path).status_code == 403, path
    r = c.get("/api/state", headers={"Cf-Access-Jwt-Assertion": "garbage"})
    assert r.status_code == 403 and r.json()["code"] == "access"
    # The unauthenticated email header Cloudflare also sends must never be trusted on its own
    assert c.get("/", headers={"Cf-Access-Authenticated-User-Email": EMAIL}).status_code == 403
    wrong = sign(key, claims(email="intruder@example.com"))
    assert c.get("/", headers={"Cf-Access-Jwt-Assertion": wrong}).status_code == 403


def test_hosted_rejects_untrusted_peer_and_wrong_host(app, key):
    token = {"Cf-Access-Jwt-Assertion": sign(key, claims())}
    assert client(app, peer="192.168.1.50").get("/", headers=token).status_code == 403
    assert client(app, host="http://127.0.0.1:8888").get("/", headers=token).status_code == 421


def test_hosted_session_csrf_and_cookies(app, key):
    c = client(app)
    token = {"Cf-Access-Jwt-Assertion": sign(key, claims())}
    r = c.get("/", headers=token)
    assert r.status_code == 200
    cookies = r.headers.get_list("set-cookie")
    session_cookie = next(x for x in cookies if x.startswith("__Host-ml_session="))
    assert "Secure" in session_cookie and "HttpOnly" in session_cookie and "SameSite=strict" in session_cookie
    assert r.headers["strict-transport-security"].startswith("max-age=")
    assert "default-src 'self'" in r.headers["content-security-policy"]
    st = c.get("/api/state", headers=token).json()
    assert st["redirect_uri"] == f"{BASE}/callback" and st["local"] is True and st["hosted"]["email"] == EMAIL
    # JWT alone is not enough for the API: the app session is required too
    bare = client(app)
    assert bare.get("/api/state", headers=token).status_code == 401
    # CSRF still enforced on writes
    assert c.put("/api/settings", json={"ui": {"theme": "dark"}}, headers=token).status_code == 403
    ok = c.put("/api/settings", json={"ui": {"theme": "dark"}},
               headers={**token, "X-CSRF-Token": c.cookies.get("ml_csrf"), "Origin": BASE})
    assert ok.status_code == 200
    # a session can't be reused under another (allowed) Access identity
    app2 = create_app(hosted=good_cfg(allowed_emails=[EMAIL, "friend@example.com"]))
    c2 = client(app2)
    c2.get("/", headers=token)
    friend = {"Cf-Access-Jwt-Assertion": sign(key, claims(email="friend@example.com"))}
    assert c2.get("/api/state", headers=friend).status_code == 401


def test_hosted_spotify_login_uses_https_redirect(app, key):
    from undertone import config
    config.update_settings({"client_id": "b" * 32})
    c = client(app)
    token = {"Cf-Access-Jwt-Assertion": sign(key, claims())}
    c.get("/", headers=token)
    r = c.post("/api/spotify/login", headers={**token, "X-CSRF-Token": c.cookies.get("ml_csrf"), "Origin": BASE})
    assert r.status_code == 200
    assert "redirect_uri=https%3A%2F%2Fmusic.example.com%2Fcallback" in r.json()["url"]
    assert c.get("/api/lan", headers=token).status_code == 403  # no LAN pairing in hosted mode


def test_startup_log_never_prints_full_emails(data_dir, monkeypatch, capsys):
    import uvicorn

    from undertone.web import server
    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: None)
    server.serve_hosted(good_cfg(allowed_emails=["alice.secret@gmail.com", "bob@example.org"]))
    out = capsys.readouterr()
    log = out.out + out.err
    assert "alice.secret" not in log and "bob@" not in log
    assert "2 allowed emails (a…@gmail.com, b…@example.org)" in log
    assert hosted.describe_emails(["x@y.z"]) == "1 allowed email (x…@y.z)"


def test_invalid_email_errors_are_masked():
    problems = hosted.validate(good_cfg(allowed_emails=["someone.private@bad"]))
    assert problems and not any("someone.private" in p for p in problems)


def test_hosted_synced_lyrics_are_truncated_and_detection_never_probes(app, key, monkeypatch):
    from undertone import storage
    from undertone.providers import detect
    con = storage.connect()
    tid = con.execute("SELECT id FROM tracks WHERE source='spotify' LIMIT 1").fetchone()["id"]
    lrc = "\n".join(f"[00:{i:02d}.00]line {i}" for i in range(1, 10))
    storage.save_lyrics(con, tid, "found", "lrclib", "\n".join(f"line {i}" for i in range(1, 10)), 1, lrc=lrc)
    con.commit()
    c = client(app)
    token = {"Cf-Access-Jwt-Assertion": sign(key, claims())}
    c.get("/", headers=token)
    d = c.get(f"/api/tracks/{tid}", headers=token).json()
    assert d["lyrics_truncated"] and [x["text"] for x in d["lyrics_lines"]] == ["line 1", "line 2", "line 3", "line 4"]
    assert c.get(f"/api/tracks/{tid}/lyrics.lrc", headers=token).status_code == 403
    monkeypatch.setattr(detect, "which", lambda name: (_ for _ in ()).throw(AssertionError("probed")))
    r = c.get("/api/providers-detect", headers=token).json()
    assert r["hosted"] and {v["state"] for v in r["results"].values()} == {"hosted"}
