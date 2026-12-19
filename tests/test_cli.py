import json
import os
import subprocess
import sys
from pathlib import Path

from undertone import cli

ROOT = Path(__file__).resolve().parents[1]


def test_status_and_catalog(demo, capsys):
    cli.main(["status"])
    out = json.loads(capsys.readouterr().out)
    assert out["liked_songs"] == 120 and out["logged_in"] is False
    cli.main(["catalog", "--lang", "ar", "--mood", "sadness>=1", "--format", "json"])
    items = json.loads(capsys.readouterr().out)
    assert items and all("ar" in it["languages"] for it in items)
    cli.main(["catalog", "--mood", "party>=3"])
    captured = capsys.readouterr()
    assert " | " in captured.out and "songs matched" in captured.err


def test_build_and_providers(demo, capsys, tmp_path):
    ids = tmp_path / "ids.txt"
    cli.main(["build", "sad arabic songs, 6 songs", "--format", "json", "--ids-out", str(ids)])
    res = json.loads(capsys.readouterr().out)
    assert len(res["tracks"]) == 6
    assert len(ids.read_text().split()) == 6
    cli.main(["providers", "--use", "ollama", "--model", "llama3"])
    out = capsys.readouterr().out
    assert "* ollama" in out and "llama3" in out


def test_shim_runs_from_source_checkout(demo):
    env = dict(os.environ, UNDERTONE_DATA=str(demo), PYTHONIOENCODING="utf-8")
    r = subprocess.run([sys.executable, str(ROOT / "undertone.py"), "status"], capture_output=True, text=True,
                       env=env, cwd=str(ROOT), encoding="utf-8")
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["liked_songs"] == 120
