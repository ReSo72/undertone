"""Which base URLs an AI provider may be pointed at (SSRF guard).

- Only http(s), a real hostname, no user-info (``http://good@evil`` tricks), no query/fragment.
- The host is resolved, and every address must pass:
  - link-local (incl. 169.254.169.254 cloud metadata), multicast, unspecified and reserved
    addresses are always refused;
  - loopback only for the local-model presets (Ollama, LM Studio), and never in hosted mode;
  - other non-public addresses (LAN) only for local presets and "custom", never in hosted mode.
- Plain ``http`` is only allowed when every address is non-public (a local server).
The check runs when a URL is saved and again before each request (DNS can change).
"""
from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlsplit

from undertone.providers.base import ProviderError

LOCAL_PRESETS = {"ollama", "lmstudio"}
LAN_ALLOWED = LOCAL_PRESETS | {"custom"}

hosted_mode = False          # set by the web app in hosted mode
resolve = socket.getaddrinfo  # replaced in tests


def normalise(url: str) -> str:
    parts = urlsplit((url or "").strip())
    path = parts.path.rstrip("/")
    return f"{parts.scheme.lower()}://{(parts.hostname or '').lower()}" + \
        (f":{parts.port}" if parts.port else "") + path


def _addresses(host: str, port: int):
    try:
        infos = resolve(host, port, proto=socket.IPPROTO_TCP)
    except (OSError, UnicodeError):
        raise ProviderError("the server address could not be resolved")
    out = []
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if getattr(ip, "ipv4_mapped", None):
            ip = ip.ipv4_mapped
        out.append(ip)
    if not out:
        raise ProviderError("the server address could not be resolved")
    return out


def check(provider_id: str, url: str, default_url: str = "", hosted: bool | None = None) -> str:
    """Validate ``url`` for ``provider_id``; return the normalised URL or raise ProviderError."""
    hosted = hosted_mode if hosted is None else hosted
    try:
        parts = urlsplit((url or "").strip())
        port = parts.port
    except ValueError:
        raise ProviderError("not a valid URL")
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ProviderError("the server URL must start with http:// or https:// and name a host")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise ProviderError("the server URL must not contain a user name or password")
    if parts.query or parts.fragment:
        raise ProviderError("the server URL must not contain a query or fragment")
    norm = normalise(url)
    is_default = default_url and norm == normalise(default_url)
    if is_default and not (hosted and provider_id in LOCAL_PRESETS):
        return norm  # built-in preset address
    port = port or (443 if parts.scheme == "https" else 80)
    addrs = _addresses(parts.hostname, port)
    all_public = True
    for ip in addrs:
        if ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip.is_reserved:
            raise ProviderError("that server address is not allowed")
        if ip.is_loopback:
            all_public = False
            if hosted or provider_id not in LOCAL_PRESETS:
                raise ProviderError("this computer's own address is only allowed for the Ollama and LM Studio "
                                    "presets, and not in hosted mode")
        elif not ip.is_global:
            all_public = False
            if hosted or provider_id not in LAN_ALLOWED:
                raise ProviderError("local network addresses are only allowed for local model servers, "
                                    "and not in hosted mode")
    if parts.scheme == "http" and all_public:
        raise ProviderError("use https for servers on the internet")
    return norm
