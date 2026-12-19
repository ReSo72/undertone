import json

import pytest

from undertone import analysis, providers, storage
from undertone.analysis import MOODS, repair_json, validate_analysis
from undertone.providers.base import Completion, Provider, ProviderError, ProviderSpec


# ------------------------------------------------------------- validation
def test_validate_clamps_and_normalises():
    v = validate_analysis({"id": "x", "languages": "AR", "moods": {"sadness": 7, "love": -2, "hope": "2", "bogus": 3},
                           "themes": ["  Lost Love ", "", "a", "b", "c", "d", "e", "f", "g", "h"], "energy": 9,
                           "basis": "vibes", "confidence": 4})
    moods = json.loads(v["moods"])
    assert set(moods) == set(MOODS)
    assert moods["sadness"] == 3 and moods["love"] == 0 and moods["hope"] == 2
    assert json.loads(v["languages"]) == ["ar"]
    themes = json.loads(v["themes"])
    assert themes[0] == "lost love" and len(themes) == 8
    assert v["energy"] == 5 and v["basis"] == "metadata" and v["confidence"] == 1.0


def test_validate_requires_id_and_tolerates_garbage():
    with pytest.raises(ValueError):
        validate_analysis({"moods": {}})
    v = validate_analysis({"id": "y", "moods": "nope", "themes": "a; b", "energy": None, "confidence": "high"})
    assert json.loads(v["moods"])["sadness"] == 0
    assert json.loads(v["themes"]) == ["a", "b"]
    assert v["energy"] is None and v["confidence"] == 0.5


@pytest.mark.parametrize("text", [
    '{"tracks": [{"key": "t1"}]}',
    '```json\n{"tracks": [{"key": "t1"}]}\n```',
    'Here you go:\n{"tracks": [{"key": "t1"},]}\nThanks!',
    '[{"key": "t1"}]',
])
def test_repair_json(text):
    items = analysis.extract_items(repair_json(text))
    assert items and items[0]["key"] == "t1"


def test_repair_json_rejects_non_json():
    with pytest.raises(ValueError):
        repair_json("I cannot help with that.")


# ---------------------------------------------------------------- storage
def _add_track(con, tid, lyrics="la la", status="found", name=None):
    storage.upsert_track(con, {"id": tid, "name": name or f"Song {tid[:4]}", "artists": [{"name": "Artist"}], "album": {"name": "A"},
                               "duration_ms": 200000}, "2026-01-01T00:00:00Z")
    storage.save_lyrics(con, tid, status, "test", lyrics if status == "found" else None)
    con.commit()


def test_edited_rows_survive_bulk_store(data_dir):
    con = storage.connect()
    _add_track(con, "a" * 22)
    analysis.apply_override(con, "a" * 22, {"moods": {"calm": 3}, "themes": ["my edit"]})
    assert not analysis.store(con, validate_analysis({"id": "a" * 22, "moods": {"party": 3}}))
    row = con.execute("SELECT moods, themes, edited FROM analysis").fetchone()
    assert json.loads(row["moods"])["calm"] == 3 and row["edited"] == 1
    assert analysis.store(con, validate_analysis({"id": "a" * 22, "moods": {"party": 3}}), force=True)


def test_partition_and_privacy_default(data_dir):
    con = storage.connect()
    _add_track(con, "a" * 22)
    _add_track(con, "b" * 22, status="instrumental")
    _add_track(con, "c" * 22, status="not_found")
    rows = analysis.pending_rows(con)
    to_ai, inst, skipped = analysis.partition(rows, send_metadata=False)
    assert [r["id"] for r in to_ai] == ["a" * 22]
    assert len(inst) == 1 and len(skipped) == 1
    msg = json.loads(analysis.build_user_message(to_ai, ["t1"], False, 3000))
    item = msg["tracks"][0]
    assert item["key"] == "t1" and "title" not in item and "artists" not in item and "id" not in item
    msg2 = json.loads(analysis.build_user_message(to_ai, ["t1"], True, 3000))
    assert msg2["tracks"][0]["title"] == "Song aaaa"


def test_estimate_tokens_scripts():
    assert analysis.estimate_tokens("a" * 400) == 101
    assert analysis.estimate_tokens("ح" * 220) > analysis.estimate_tokens("a" * 220)


# -------------------------------------------------------------------- run
class FakeProvider(Provider):
    def __init__(self, replies, price=(1.0, 5.0)):
        super().__init__(ProviderSpec("fake", "Fake", "fake", needs_key=False, default_model="m"), {}, None,
                         sleep=lambda s: None)
        self.replies = list(replies)
        self.calls = []
        self._price = price

    def _complete(self, system, user, *, schema, max_tokens):
        self.calls.append(json.loads(user))
        r = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(r, Exception):
            raise r
        return Completion(r(self.calls[-1]) if callable(r) else r, 100, 50)

    def price(self):
        return self._price


def answer_all(msg, drop=()):
    return json.dumps({"tracks": [{"key": t["key"], "languages": ["en"], "moods": {"sadness": 2}, "themes": ["x"],
                                   "summary": "s", "energy": 2, "basis": "lyrics", "confidence": 0.9}
                                  for t in msg["tracks"] if t["key"] not in drop]})


def test_run_batches_repairs_missing_and_costs(data_dir):
    con = storage.connect()
    for i in range(5):
        _add_track(con, f"{i}" * 22)
    _add_track(con, "z" * 22, status="instrumental")
    settings = {"analysis": {"batch_size": 3, "concurrency": 2, "max_chars": 100, "send_metadata": False}}
    # first batch drops t2; the repair pass asks for it alone
    prov = FakeProvider([lambda m: answer_all(m, drop=("t2",) if len(m["tracks"]) == 3 else ())])
    totals = analysis.run(con, prov, settings)
    assert totals["analysed"] == 5 and totals["failed"] == 0 and totals["instrumental"] == 1
    assert con.execute("SELECT COUNT(*) FROM analysis").fetchone()[0] == 6
    assert totals["cost_usd"] == pytest.approx((totals["input_tokens"] * 1 + totals["output_tokens"] * 5) / 1e6, abs=1e-4)
    assert all(len(c["tracks"]) <= 3 for c in prov.calls)


def test_run_records_batch_failure_and_resumes(data_dir):
    con = storage.connect()
    for i in range(4):
        _add_track(con, f"{i}" * 22)
    settings = {"analysis": {"batch_size": 2, "concurrency": 1, "max_chars": 100, "send_metadata": False}}
    prov = FakeProvider([ProviderError("boom"), answer_all])
    totals = analysis.run(con, prov, settings)
    assert totals["analysed"] == 2 and totals["failed"] == 2 and totals["errors"] == ["boom"]
    totals2 = analysis.run(con, FakeProvider([answer_all]), settings)  # resume: only the 2 missing
    assert totals2["analysed"] == 2
    assert con.execute("SELECT COUNT(*) FROM analysis").fetchone()[0] == 4


def test_auth_failure_stops_the_job(data_dir):
    import threading
    con = storage.connect()
    for i in range(6):
        _add_track(con, f"{i}" * 22)
    settings = {"analysis": {"batch_size": 1, "concurrency": 1, "max_chars": 100, "send_metadata": False}}
    prov = FakeProvider([ProviderError("Anthropic rejected the API key (401)", status=401)])
    cancel = threading.Event()
    totals = analysis.run(con, prov, settings, cancel=cancel)
    assert cancel.is_set() and len(prov.calls) == 1 and totals["cancelled"]


def test_estimate_uses_known_pricing(demo):
    con = storage.connect()
    prov = providers.get("anthropic")
    est = analysis.estimate(con, prov)
    assert est["tracks"] > 0 and est["input_tokens"] > 0 and est["cost_usd"] is not None
    assert est["model"] == "claude-sonnet-5-5"
    prov2 = providers.get("ollama")
    assert analysis.estimate(con, prov2)["cost_usd"] == 0.0


def test_claude_code_export_import_roundtrip(demo, tmp_path):
    con = storage.connect()
    out = tmp_path / "batches"
    exp = analysis.export_pending(con, out, batch_size=5)
    assert exp["pending"] > 0 and exp["batches"]
    batch = json.loads((out / "batch_001.json").read_text(encoding="utf-8"))
    result = {"tracks": [{"id": t["id"], "languages": ["en"], "moods": {"hope": 3}, "themes": ["t"], "summary": "s",
                          "energy": 3, "basis": "lyrics", "confidence": 0.8} for t in batch["tracks"]]
              + [{"id": "unknown_track_id_0000000", "moods": {}}]}
    (out / "result_001.json").write_text(json.dumps(result), encoding="utf-8")
    r = analysis.import_results(con, [out])
    assert r["imported"] == len(batch["tracks"])
    assert any("unknown track id" in p for p in r["problems"])
