"""Hosted mode: Undertone behind a TLS reverse proxy protected by Cloudflare Access.

Settings live under ``hosted`` in config.json (see docs/DEPLOY.md):

    base_url         public https URL, e.g. https://music.example.com
    cf_team          <team>.cloudflareaccess.com
    cf_aud           the Access application's AUD tag
    allowed_emails   emails allowed in (also enforce this in the Access policy)
    trusted_proxies  IPs/CIDRs the proxy connects from (cloudflared: 127.0.0.1)
    hsts             send Strict-Transport-Security
"""
from __future__ import annotations

import ipaddress
import re
from urllib.parse import urlsplit

from undertone.web.cfaccess import CloudflareAccess, normalise_team

DEFAULTS = {"base_url": "", "cf_team": "", "cf_aud": "", "allowed_emails": [],
            "trusted_proxies": ["127.0.0.1", "::1"], "hsts": True}
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def merged(cfg: dict | None) -> dict:
    out = dict(DEFAULTS)
    out.update({k: v for k, v in (cfg or {}).items() if v is not None and v != "" and v != []})
    out["base_url"] = (out.get("base_url") or "").strip().rstrip("/")
    out["cf_team"] = normalise_team(out.get("cf_team") or "")
    return out


def validate(cfg: dict) -> list[str]:
    """Return a list of problems; hosted mode refuses to start unless it's empty."""
    errors = []
    base = cfg.get("base_url") or ""
    parts = urlsplit(base)
    if parts.scheme != "https" or not parts.hostname:
        errors.append("base_url must be the public https:// address, e.g. https://music.example.com")
    elif parts.username is not None or parts.password is not None or "@" in parts.netloc:
        errors.append("base_url must not contain a user name or password")
    elif parts.path not in ("", "/") or parts.query or parts.fragment:
        errors.append("base_url must not contain a path, query or fragment (serve Undertone at the root of a host)")
    if not re.fullmatch(r"[a-z0-9-]+\.cloudflareaccess\.com", cfg.get("cf_team") or ""):
        errors.append("cf_team must be your Cloudflare Access team domain, e.g. myteam.cloudflareaccess.com")
    if not re.fullmatch(r"[A-Za-z0-9]{32,128}", (cfg.get("cf_aud") or "").strip()):
        errors.append("cf_aud must be the Access application's Application Audience (AUD) tag")
    emails = cfg.get("allowed_emails") or []
    if not emails:
        errors.append("allowed_emails needs at least one email address")
    for e in emails:
        if not _EMAIL.match(str(e).strip()):
            errors.append(f"not an email address: {mask_email(e)!r}")
    proxies = cfg.get("trusted_proxies") or []
    if not proxies:
        errors.append("trusted_proxies needs the address the proxy connects from (cloudflared on this machine: 127.0.0.1)")
    for p in proxies:
        try:
            net = ipaddress.ip_network(str(p).strip(), strict=False)
            if net.prefixlen == 0:
                errors.append(f"trusted_proxies must not trust every address ({p})")
        except ValueError:
            errors.append(f"not an IP address or CIDR range: {p!r}")
    return errors


def proxy_networks(cfg: dict):
    return [ipaddress.ip_network(str(p).strip(), strict=False) for p in cfg.get("trusted_proxies") or []]


def is_trusted(peer: str | None, networks) -> bool:
    if not peer:
        return False
    try:
        ip = ipaddress.ip_address(peer)
    except ValueError:
        return False
    return any(ip in net for net in networks)


def host_header(cfg: dict) -> str:
    """The Host header the proxy forwards (host, plus :port when non-default)."""
    parts = urlsplit(cfg["base_url"])
    return parts.netloc.lower()


def build_access(cfg: dict) -> CloudflareAccess:
    return CloudflareAccess(cfg["cf_team"], cfg["cf_aud"], cfg["allowed_emails"])


def mask_email(e) -> str:
    """For logs: the first character and the domain only (a…@example.com). Never log full addresses."""
    e = str(e).strip()
    local, at, domain = e.rpartition("@")
    if not at:
        return (e[:1] + "…") if e else ""
    return f"{local[:1]}…@{domain}"


def describe_emails(emails) -> str:
    """'1 allowed email (a…@gmail.com)' / '3 allowed emails (a…@x.com, b…@y.com, ...)'."""
    emails = [str(e) for e in emails or []]
    n = len(emails)
    shown = ", ".join(mask_email(e) for e in emails[:3]) + (", ..." if n > 3 else "")
    return f"{n} allowed email{'' if n == 1 else 's'}" + (f" ({shown})" if n else "")
