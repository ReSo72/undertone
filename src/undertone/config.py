"""Paths and non-secret settings.

The data directory holds everything private: the SQLite cache, the Spotify
token, settings and (when no OS keyring is available) API keys. Resolution:

1. ``UNDERTONE_DATA`` environment variable;
2. otherwise the per-user data directory
   (``%APPDATA%\\undertone`` on Windows, ``~/Library/Application Support/undertone``
   on macOS, ``$XDG_DATA_HOME/undertone`` or ``~/.local/share/undertone`` elsewhere).

A source checkout's ``undertone.py`` shim sets ``UNDERTONE_DATA`` to ``./data`` so
the Claude Code skill keeps working on the existing cache.
"""
from __future__ import annotations

import copy
import json
import os
import sys
import threading
from pathlib import Path

REDIRECT_PORT = 8888
REDIRECT_URI = f"http://127.0.0.1:{REDIRECT_PORT}/callback"


def redirect_uri(port: int = REDIRECT_PORT) -> str:
    return f"http://127.0.0.1:{port}/callback"

_lock = threading.RLock()


def default_data_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "undertone"


_warned: set = set()
MIGRATED_FROM: set = set()  # 1.0 folders this process moved or redirected from (keychain migration needs them)


def _deprecated(msg: str):
    if msg not in _warned:
        _warned.add(msg)
        print(f"warning: {msg}", file=sys.stderr)


def legacy_data_dir() -> Path:
    """Where 1.0 ("moodlist") kept its data by default."""
    return default_data_dir().parent / "moodlist"


def data_dir() -> Path:
    env = os.environ.get("UNDERTONE_DATA")
    if env:
        return Path(env).expanduser()
    old_env = os.environ.get("MOODLIST_DATA")
    if old_env:
        _deprecated("MOODLIST_DATA is deprecated; set UNDERTONE_DATA instead")
        p = Path(old_env).expanduser()
        sibling = p.parent / "undertone" if p.name == "moodlist" else None
        if not p.exists() and sibling and sibling.is_dir():
            MIGRATED_FROM.add(str(p))  # the folder was moved (e.g. /var/lib/moodlist -> /var/lib/undertone)
            return sibling
        return p
    new = default_data_dir()
    old = legacy_data_dir()
    if not new.exists() and old.is_dir():
        try:  # one-time migration of the 1.0 per-user data folder
            MIGRATED_FROM.add(str(old))
            old.rename(new)
        except OSError:
            return old
    return new


def ensure_data_dir() -> Path:
    d = data_dir()
    d.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        try:
            os.chmod(d, 0o700)
        except OSError:
            pass
    return d


def db_path() -> Path:
    return data_dir() / "undertone.db"


def legacy_db_path() -> Path:
    return data_dir() / "moodlist.db"


def config_path() -> Path:
    return data_dir() / "config.json"


def token_path() -> Path:
    return data_dir() / "token.json"


def batch_dir() -> Path:
    return data_dir() / "batches"


def load_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default
    except json.JSONDecodeError:
        return default


def save_json(path: Path, obj, private: bool = False):
    """Atomic write. ``private`` files get 0600 where the OS supports it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    data = json.dumps(obj, ensure_ascii=False, indent=2)
    if private and os.name == "posix":
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(data)
    else:
        tmp.write_text(data, encoding="utf-8")
    tmp.replace(path)
    if private and os.name == "posix":
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass


DEFAULT_SETTINGS = {
    "client_id": "",
    "provider": "anthropic",
    "providers": {},          # per-provider {model, base_url, price_in, price_out}
    "analysis": {
        "batch_size": 20,
        "concurrency": 2,
        "max_chars": 3000,
        # Send song title/artist to the AI provider. Off by default: the AI only
        # sees lyrics from public lyric sites, keyed by an opaque per-batch id.
        "send_metadata": False,
    },
    # ytmusic: YouTube Music lyrics via the unofficial ytmusicapi package. Off unless the user opts in.
    # netease: NetEase Cloud Music lyrics (unofficial public endpoints, read-only). Off unless the user opts in.
    # full_view_hosted: show complete lyrics in hosted mode (otherwise only the opening lines).
    "lyrics": {"workers": 3, "ytmusic": False, "netease": False, "full_view_hosted": False},
    # Delete all Spotify-derived data automatically if Spotify reports that access was revoked.
    "spotify": {"auto_delete_on_revoke": False},
    # Album/song covers: images are fetched by this server from the platforms' image hosts and cached
    # under <data>/art (the browser only talks to Undertone). Off: no cover images are downloaded.
    "covers": {"enabled": True, "cache_mb": 300},
    "ui": {"lang": "en", "theme": "system"},
    # Hosted mode (undertone web --hosted): see docs/DEPLOY.md
    "hosted": {"base_url": "", "cf_team": "", "cf_aud": "", "allowed_emails": [],
               "trusted_proxies": ["127.0.0.1", "::1"], "hsts": True},
}


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load_settings() -> dict:
    with _lock:
        return _merge(DEFAULT_SETTINGS, load_json(config_path(), {}) or {})


def save_settings(settings: dict) -> dict:
    with _lock:
        merged = _merge(DEFAULT_SETTINGS, settings)
        save_json(config_path(), merged, private=True)
        return merged


def update_settings(patch: dict) -> dict:
    with _lock:
        return save_settings(_merge(load_settings(), patch))


def client_id() -> str:
    return os.environ.get("SPOTIFY_CLIENT_ID") or load_settings().get("client_id") or ""
