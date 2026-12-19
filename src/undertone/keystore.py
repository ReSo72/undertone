"""Local API-key storage, bound to the provider URL each key was saved for.

Keys are kept in the OS keyring when the optional ``keyring`` package and a real
backend are available, otherwise in ``<data>/secrets.json`` with 0600
permissions. Each key is stored together with the (normalised) base URL it was
saved with, and :func:`get_key` only returns it for that same URL. Changing a
provider's URL therefore can never redirect a stored key to another server.
Keys are never logged and never returned by the web API.
"""
from __future__ import annotations

import json
import threading

from undertone import config

SERVICE = "undertone"  # base name; the keyring service is namespaced per data folder (see _service())
_lock = threading.Lock()
_keyring_state: dict = {}


def _keyring():
    """Return the keyring module if usable, else None (cached)."""
    if "mod" in _keyring_state:
        return _keyring_state["mod"]
    mod = None
    try:
        import keyring
        from keyring.backends import fail
        backend = keyring.get_keyring()
        if not isinstance(backend, fail.Keyring) and "null" not in type(backend).__name__.lower():
            mod = keyring
    except Exception:
        mod = None
    _keyring_state["mod"] = mod
    return mod


def _hash_path(path) -> str:
    import hashlib
    from pathlib import Path
    folder = str(Path(path).expanduser().resolve()).lower()
    return hashlib.sha256(folder.encode()).hexdigest()[:12]


def _folder_hash() -> str:
    return _hash_path(config.data_dir())


def _service() -> str:
    """One keychain namespace per data folder, so two installs (or a demo folder) never share keys."""
    return f"{SERVICE}:{_folder_hash()}"


def _legacy_services():
    """1.0 namespaced keys as moodlist:<hash of its data folder>. That folder may have been renamed since,
    so try every place it could have been: this folder, the 1.0 default, MOODLIST_DATA, and any folder
    this process migrated from."""
    import os
    paths = [config.data_dir(), config.legacy_data_dir(), *config.MIGRATED_FROM]
    if os.environ.get("MOODLIST_DATA"):
        paths.append(os.environ["MOODLIST_DATA"])
    seen, out = set(), []
    for p in paths:
        svc = f"moodlist:{_hash_path(p)}"
        if svc not in seen:
            seen.add(svc)
            out.append(svc)
    return out


def _migrate_from_legacy(kr, provider_id: str):
    """Move a key stored under the 1.0 ("moodlist") keychain name to the new one."""
    for old in _legacy_services():
        try:
            v = kr.get_password(old, provider_id)
        except Exception:
            v = None
        if v:
            try:
                kr.set_password(_service(), provider_id, v)
                kr.delete_password(old, provider_id)
            except Exception:
                return v
            return v
    return None


def backend_name() -> str:
    return "os-keyring" if _keyring() else "file"


def _file():
    return config.data_dir() / "secrets.json"


def _read_file() -> dict:
    return config.load_json(_file(), {}) or {}


def _norm(url: str | None) -> str:
    from undertone.providers.urlpolicy import normalise
    return normalise(url) if url else ""


def _decode(raw) -> dict | None:
    """Stored value -> {"key", "url"}. Legacy plain strings are bound to the provider's default URL."""
    if not raw:
        return None
    if isinstance(raw, dict):
        return raw if raw.get("key") else None
    if isinstance(raw, str) and raw.startswith("{"):
        try:
            d = json.loads(raw)
            return d if isinstance(d, dict) and d.get("key") else None
        except json.JSONDecodeError:
            return None
    return {"key": raw, "url": None}  # legacy: unbound


def _default_url(provider_id: str) -> str:
    try:
        from undertone.providers import SPECS
        return SPECS[provider_id].base_url
    except Exception:
        return ""


def _entry(provider_id: str) -> dict | None:
    kr = _keyring()
    if kr:
        try:
            e = _decode(kr.get_password(_service(), provider_id) or _migrate_from_legacy(kr, provider_id))
            if e:
                return e
        except Exception:
            pass
    return _decode(_read_file().get(provider_id))


def get_key(provider_id: str, url: str | None = None) -> str | None:
    """The key for ``provider_id`` if it was saved for ``url`` (default: the provider's preset URL)."""
    e = _entry(provider_id)
    if not e:
        return None
    bound = _norm(e.get("url") or _default_url(provider_id))
    wanted = _norm(url or _default_url(provider_id))
    return e["key"] if bound and bound == wanted else None


def has_key(provider_id: str, url: str | None = None) -> bool:
    return bool(get_key(provider_id, url))


def set_key(provider_id: str, key: str, url: str | None = None):
    key = (key or "").strip()
    if not key:
        return delete_key(provider_id)
    value = {"key": key, "url": _norm(url or _default_url(provider_id))}
    with _lock:
        kr = _keyring()
        if kr:
            try:
                kr.set_password(_service(), provider_id, json.dumps(value))
                data = _read_file()
                if data.pop(provider_id, None) is not None:
                    config.save_json(_file(), data, private=True)
                return
            except Exception:
                pass
        data = _read_file()
        data[provider_id] = value
        config.save_json(_file(), data, private=True)


def delete_key(provider_id: str):
    with _lock:
        kr = _keyring()
        if kr:
            try:
                kr.delete_password(_service(), provider_id)
            except Exception:
                pass
        data = _read_file()
        if data.pop(provider_id, None) is not None:
            config.save_json(_file(), data, private=True)


def mask(key: str | None) -> str:
    if not key:
        return ""
    return ("•" * 6) + key[-4:] if len(key) > 8 else "•" * 6
