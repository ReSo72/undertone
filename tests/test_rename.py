"""1.1 rename (moodlist -> Undertone): data, keys and commands migrate."""
import sqlite3
import subprocess
import sys
from pathlib import Path

from undertone import config, keystore, storage

ROOT = Path(__file__).resolve().parents[1]


def test_legacy_env_var_still_works(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("UNDERTONE_DATA", raising=False)
    monkeypatch.setenv("MOODLIST_DATA", str(tmp_path / "old"))
    config._warned.clear()
    assert config.data_dir() == tmp_path / "old"
    assert "MOODLIST_DATA is deprecated" in capsys.readouterr().err


def test_legacy_default_folder_is_moved(tmp_path, monkeypatch):
    monkeypatch.delenv("UNDERTONE_DATA", raising=False)
    monkeypatch.delenv("MOODLIST_DATA", raising=False)
    monkeypatch.setattr(config, "default_data_dir", lambda: tmp_path / "undertone")
    (tmp_path / "moodlist").mkdir()
    (tmp_path / "moodlist" / "config.json").write_text("{}")
    assert config.data_dir() == tmp_path / "undertone"
    assert (tmp_path / "undertone" / "config.json").exists() and not (tmp_path / "moodlist").exists()


def test_legacy_database_is_renamed(data_dir):
    data_dir.mkdir(parents=True, exist_ok=True)
    old = data_dir / "moodlist.db"
    c = sqlite3.connect(old)
    c.execute("CREATE TABLE tracks (id TEXT PRIMARY KEY, uri TEXT, name TEXT, artists TEXT, album TEXT, duration_ms INTEGER, "
              "explicit INTEGER, popularity INTEGER, added_at TEXT, isrc TEXT, liked INTEGER DEFAULT 1)")
    c.execute("INSERT INTO tracks(id, name, artists) VALUES('x', 'kept', '[\"a\"]')")
    c.commit()
    c.close()
    storage.reset_init_cache()
    con = storage.connect()
    assert con.execute("SELECT name FROM tracks WHERE id='x'").fetchone()[0] == "kept"
    assert (data_dir / "undertone.db").exists() and not old.exists()


def test_legacy_keychain_entries_move(data_dir, monkeypatch):
    store = {}

    class FakeKeyring:
        get_password = staticmethod(lambda s, u: store.get((s, u)))
        set_password = staticmethod(lambda s, u, v: store.__setitem__((s, u), v))
        delete_password = staticmethod(lambda s, u: store.pop((s, u), None))
    monkeypatch.setitem(keystore._keyring_state, "mod", FakeKeyring)
    store[(f"moodlist:{keystore._folder_hash()}", "anthropic")] = '{"key": "sk-old", "url": "https://api.anthropic.com"}'
    assert keystore.get_key("anthropic") == "sk-old"
    assert (keystore._service(), "anthropic") in store
    assert not any(s.startswith("moodlist:") for s, _ in store)


def test_moodlist_alias_still_runs(demo):
    import os
    env = dict(os.environ, UNDERTONE_DATA=str(demo), PYTHONIOENCODING="utf-8")
    r = subprocess.run([sys.executable, str(ROOT / "moodlist.py"), "status"], capture_output=True, text=True,
                       env=env, cwd=str(ROOT), encoding="utf-8")
    assert r.returncode == 0 and "now undertone.py" in r.stderr and '"liked_songs": 120' in r.stdout
