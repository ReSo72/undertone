"""Find local AI tools on the machine running Undertone: Claude Code, Ollama, LM Studio.

Each check answers ``state``: ``detected`` (ready), ``not_running`` (installed or configured but not
answering, or not signed in), ``not_installed``, or ``hosted`` (a hosted Undertone never probes: local
providers need the machine running Undertone, and a visitor's network is never touched). A check never
prompts, never sends a key, and only talks to:

- the ``claude`` CLI (``claude --version`` and ``claude auth status --json``; only the signed-in flag and
  sign-in method are kept, never the e-mail or organisation);
- the provider's saved base URL, after it passes the same URL policy as real calls (loopback or LAN only
  for the local presets), with redirects off, a 2-second timeout and a small size cap.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from undertone import net
from undertone.providers import urlpolicy
from undertone.providers.base import ProviderError

SUGGESTED_OLLAMA = "qwen3:8b"          # good small multilingual model (Arabic + English) for analysis
SUGGESTED_LMSTUDIO = "qwen3-8b"
TIMEOUT = 2.0

# Replace in tests.
which = shutil.which
run = subprocess.run


def _cli(args: list[str], timeout: float = 8.0) -> tuple[int, str]:
    """Run a CLI with no shell, no stdin (so it can never wait for input) and a timeout."""
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        p = run(args, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout,
                encoding="utf-8", errors="replace", **kw)
    except (OSError, subprocess.SubprocessError, ValueError):
        return -1, ""
    return p.returncode, (p.stdout or "")[:20000]


def claude_code() -> dict:
    out = {"id": "claude_code", "installed": False, "signed_in": None, "version": None}
    exe = which("claude")
    if not exe:
        return {**out, "state": "not_installed", "fix": "install_claude"}
    out["installed"] = True
    code, ver = _cli([exe, "--version"])
    if code == 0 and ver.strip():
        out["version"] = ver.strip().splitlines()[0][:60]
    code, raw = _cli([exe, "auth", "status", "--json"], timeout=10)
    try:
        st = json.loads(raw) if raw.strip() else {}
    except ValueError:
        st = {}
    if isinstance(st, dict) and "loggedIn" in st:
        out["signed_in"] = bool(st.get("loggedIn"))
        method = st.get("authMethod")
        out["auth_method"] = method if isinstance(method, str) and len(method) < 40 else None
    elif code != 0 and out["version"] is None:
        return {**out, "state": "not_running", "fix": "reinstall_claude"}
    if out["signed_in"] is False:
        return {**out, "state": "not_running", "fix": "sign_in_claude"}
    return {**out, "state": "detected", "fix": None}


def _probe(pid: str, base_url: str, default_url: str, path: str):
    """GET <base>/<path> on a local model server, under the URL policy. Returns parsed JSON, or None."""
    try:
        urlpolicy.check(pid, base_url, default_url)
    except ProviderError:
        return "blocked"
    root = base_url.rstrip("/")
    if root.endswith("/v1"):
        root = root[:-3]
    r = net.request("GET", f"{root}{path}", timeout=TIMEOUT, follow_redirects=False, max_bytes=512 * 1024)
    if r.status != 200:
        return None
    try:
        return r.json()
    except ValueError:
        return None


def _lmstudio_installed() -> bool:
    if which("lms"):
        return True
    home = Path.home()
    cands = [home / ".lmstudio", home / ".cache" / "lm-studio"]
    if sys.platform == "darwin":
        cands.append(Path("/Applications/LM Studio.app"))
    if os.name == "nt":
        la = os.environ.get("LOCALAPPDATA")
        if la:
            cands.append(Path(la) / "Programs" / "LM Studio")
            cands.append(Path(la) / "Programs" / "lm-studio")
    return any(p.exists() for p in cands)


def ollama(base_url: str, default_url: str) -> dict:
    out = {"id": "ollama", "installed": bool(which("ollama")), "models": [], "base_url": base_url,
           "suggested_model": SUGGESTED_OLLAMA}
    tags = _probe("ollama", base_url, default_url, "/api/tags")
    if tags == "blocked":
        return {**out, "state": "not_running", "fix": "url_blocked"}
    if not isinstance(tags, dict):
        return {**out, "state": "not_running" if out["installed"] else "not_installed",
                "fix": "start_ollama" if out["installed"] else "install_ollama"}
    out["installed"] = True
    out["models"] = [m.get("name") for m in tags.get("models") or [] if isinstance(m, dict) and m.get("name")][:100]
    ver = _probe("ollama", base_url, default_url, "/api/version")
    if isinstance(ver, dict) and isinstance(ver.get("version"), str):
        out["version"] = ver["version"][:30]
    if not out["models"]:
        return {**out, "state": "detected", "fix": "pull_model"}
    return {**out, "state": "detected", "fix": None}


def lmstudio(base_url: str, default_url: str) -> dict:
    out = {"id": "lmstudio", "installed": _lmstudio_installed(), "models": [], "loaded": [], "base_url": base_url,
           "suggested_model": SUGGESTED_LMSTUDIO}
    rich = _probe("lmstudio", base_url, default_url, "/api/v0/models")  # LM Studio's own API: says what's loaded
    if rich == "blocked":
        return {**out, "state": "not_running", "fix": "url_blocked"}
    data = rich if isinstance(rich, dict) else _probe("lmstudio", base_url, default_url, "/v1/models")
    if not isinstance(data, dict):
        return {**out, "state": "not_running" if out["installed"] else "not_installed",
                "fix": "start_lmstudio" if out["installed"] else "install_lmstudio"}
    out["installed"] = True
    items = [m for m in data.get("data") or [] if isinstance(m, dict) and m.get("id")]
    chat = [m for m in items if m.get("type", "llm") in ("llm", "vlm")]  # not embedding models
    out["models"] = [m["id"] for m in chat][:100]
    if isinstance(rich, dict):
        out["loaded"] = [m["id"] for m in chat if m.get("state") == "loaded"][:20]
    if not out["models"]:
        return {**out, "state": "detected", "fix": "download_model"}
    if isinstance(rich, dict) and not out["loaded"]:
        return {**out, "state": "detected", "fix": "load_model"}
    return {**out, "state": "detected", "fix": None}


def detect(settings: dict, only: str | None = None, hosted: bool = False) -> dict:
    """{provider id: status} for the local providers (or just ``only``)."""
    from undertone import providers
    ids = [only] if only else ["claude_code", "ollama", "lmstudio"]
    out = {}
    for pid in ids:
        if pid not in ("claude_code", "ollama", "lmstudio"):
            continue
        if hosted:
            out[pid] = {"id": pid, "state": "hosted", "fix": "hosted"}
            continue
        spec = providers.spec(pid)
        base = ((settings.get("providers") or {}).get(pid) or {}).get("base_url") or spec.base_url
        if pid == "claude_code":
            out[pid] = claude_code()
        elif pid == "ollama":
            out[pid] = ollama(base, spec.base_url)
        else:
            out[pid] = lmstudio(base, spec.base_url)
    return out
