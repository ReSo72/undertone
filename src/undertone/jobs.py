"""Background jobs (sync, lyrics, analysis, cover art) with progress, cancel and resume.

Jobs are persisted in the ``jobs`` table. Work is naturally resumable: lyrics
and analysis jobs only process songs that still need it, so "resume" simply
starts the same kind of job again. A job left ``running`` by a crash or restart
is marked ``interrupted`` at start-up.
"""
from __future__ import annotations

import json
import threading
import time
import traceback
import uuid

from undertone import analysis, art, config, lyrics, providers, spotify, storage

KINDS = ("sync", "lyrics", "analysis", "art")


class JobManager:
    def __init__(self):
        self._lock = threading.Lock()
        self._threads: dict[str, threading.Thread] = {}
        self._cancel: dict[str, threading.Event] = {}
        self._live: dict[str, dict] = {}
        con = storage.connect()
        con.execute("UPDATE jobs SET status='interrupted', updated_at=? WHERE status IN ('running','queued')",
                    (time.time(),))
        con.commit()
        con.close()

    # ---------------------------------------------------------------- queries
    def list(self, limit=30) -> list[dict]:
        con = storage.connect()
        try:
            rows = con.execute("SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        finally:
            con.close()
        out = []
        for r in rows:
            d = dict(r)
            d["params"] = storage.jl(d["params"], {})
            d["result"] = storage.jl(d["result"], None)
            live = self._live.get(d["id"])
            if live:
                d.update(live)
            out.append(d)
        return out

    def get(self, job_id) -> dict | None:
        return next((j for j in self.list(200) if j["id"] == job_id), None)

    def running(self, kind=None) -> list[str]:
        with self._lock:
            return [jid for jid, t in self._threads.items() if t.is_alive()
                    and (kind is None or self._live.get(jid, {}).get("kind") == kind)]

    # ---------------------------------------------------------------- control
    def start(self, kind: str, params: dict | None = None) -> dict:
        if kind not in KINDS:
            raise ValueError(f"unknown job kind '{kind}'")
        if self.running(kind):
            raise RuntimeError(f"a {kind} job is already running")
        params = params or {}
        job_id = uuid.uuid4().hex[:12]
        now = time.time()
        con = storage.connect()
        con.execute("INSERT INTO jobs(id,kind,status,params,progress,total,message,created_at,updated_at)"
                    " VALUES(?,?,?,?,0,0,'',?,?)", (job_id, kind, "running", json.dumps(params), now, now))
        con.commit()
        con.close()
        cancel = threading.Event()
        self._live[job_id] = {"kind": kind, "status": "running", "progress": 0, "total": 0, "message": ""}
        t = threading.Thread(target=self._run, args=(job_id, kind, params, cancel), daemon=True,
                             name=f"job-{kind}-{job_id}")
        with self._lock:
            self._threads[job_id] = t
            self._cancel[job_id] = cancel
        t.start()
        return {"id": job_id, "kind": kind, "status": "running"}

    def cancel(self, job_id) -> bool:
        ev = self._cancel.get(job_id)
        if ev:
            ev.set()
            return True
        return False

    def resume(self, job_id) -> dict:
        job = self.get(job_id)
        if not job:
            raise KeyError(job_id)
        return self.start(job["kind"], job["params"])

    def wait(self, job_id, timeout=None):
        t = self._threads.get(job_id)
        if t:
            t.join(timeout)

    # --------------------------------------------------------------- internals
    def _update(self, job_id, **kw):
        live = self._live.setdefault(job_id, {})
        live.update(kw)
        now = time.time()
        if kw.get("_flush") or now - live.get("_last_flush", 0) > 1.0 or "status" in kw:
            live["_last_flush"] = now
            con = storage.connect()
            fields = {k: v for k, v in live.items() if k in ("status", "progress", "total", "message", "error",
                                                             "result")}
            if "result" in fields and not isinstance(fields["result"], str):
                fields["result"] = json.dumps(fields["result"], ensure_ascii=False)
            sets = ", ".join(f"{k}=?" for k in fields) + ", updated_at=?"
            con.execute(f"UPDATE jobs SET {sets} WHERE id=?", [*fields.values(), now, job_id])
            con.commit()
            con.close()

    def _run(self, job_id, kind, params, cancel):
        con = storage.connect()
        try:
            if kind == "sync":
                result = self._sync(job_id, con, params, cancel)
            elif kind == "lyrics":
                result = self._lyrics(job_id, con, params, cancel)
            elif kind == "art":
                result = self._art(job_id, con, params, cancel)
            else:
                result = self._analysis(job_id, con, params, cancel)
            status = "cancelled" if cancel.is_set() else "done"
            self._update(job_id, status=status, result=result, message=self._summary(kind, result), _flush=True)
            if kind == "sync" and status == "done":
                self._after_sync(con)
        except Exception as e:  # report, never crash the server
            msg = str(e) or type(e).__name__
            self._update(job_id, status="failed", error=msg[:500], message=msg[:200], _flush=True)
            if config.load_settings().get("debug"):
                traceback.print_exc()
        finally:
            con.close()
            with self._lock:
                self._cancel.pop(job_id, None)
            self._live.pop(job_id, None)

    @staticmethod
    def _summary(kind, r) -> str:
        if not isinstance(r, dict):
            return ""
        if kind == "sync":
            return f"{r.get('new', 0)} new, {r.get('liked_songs', 0)} liked songs"
        if kind == "art":
            waiting = r.get("pending", 0) - r.get("checked", 0)
            return (f"{r.get('found', 0)} covers found for {r.get('checked', 0)} songs"
                    + (f", {waiting} waiting (platform not connected or out of quota)" if waiting > 0 else ""))
        if kind == "lyrics":
            return ", ".join(f"{v} {k.replace('_', ' ')}" for k, v in r.items()) or "nothing to fetch"
        return (f"{r.get('analysed', 0)} analysed, {r.get('failed', 0)} failed"
                + (f", {r.get('skipped_no_lyrics')} without lyrics skipped" if r.get("skipped_no_lyrics") else ""))

    def _sync(self, job_id, con, params, cancel):
        """Sync one music source, or every connected library source in turn."""
        from undertone import sources
        wanted = [params["source"]] if params.get("source") else [
            sid for sid, cls in sources.CLASSES.items() if cls.spec.library and sources.get(sid).connected()
            and (not cls.spec.feature_flag or sources.settings_for(sid).get("enabled"))]
        if not wanted:
            raise RuntimeError("connect a music source first (Settings > Music sources)")
        results = {}
        for sid in wanted:
            if cancel.is_set():
                break
            label = sources.SPECS[sid].label
            src = sources.get(sid)
            try:
                results[sid] = src.sync(con, full=bool(params.get("full")), cancel=cancel,
                                        progress=lambda d, t, lb=label: self._update(
                                            job_id, progress=d, total=t, message=f"{lb}: {d} / {t}"))
            except sources.SourceError as e:
                if len(wanted) == 1:
                    raise
                results[sid] = {"error": str(e)}
        new = sum(r.get("new", 0) for r in results.values())
        liked = storage.counts(con)["liked_songs"]
        return {"new": new, "liked_songs": liked, "sources": results}

    def _after_sync(self, con):
        """Fetch covers for songs that came in without one (a quiet background job)."""
        try:
            if art.enabled() and storage.art_pending(con, retry_after=art.CHECK_TTL) and not self.running("art"):
                self.start("art", {"auto": True})
        except Exception:
            pass  # a cover backfill must never turn a finished sync into an error

    def _art(self, job_id, con, params, cancel):
        if not art.enabled():
            raise RuntimeError("covers are turned off in Settings")
        return art.backfill(con, cancel=cancel, source=params.get("source"),
                            progress=lambda d, t: self._update(job_id, progress=d, total=t, message=f"{d} / {t}"))

    def _lyrics(self, job_id, con, params, cancel):
        rows = lyrics.pending_rows(con, retry_missing=bool(params.get("retry_missing")), limit=params.get("limit"))
        self._update(job_id, total=len(rows), message=f"0 / {len(rows)}")
        lset = config.load_settings()["lyrics"]
        workers = int(params.get("workers") or lset["workers"])
        return lyrics.run(con, rows, workers=workers, cancel=cancel, use_ytmusic=bool(lset.get("ytmusic")),
                          use_netease=bool(lset.get("netease")),
                          progress=lambda d, t, c: self._update(job_id, progress=d, total=t, message=f"{d} / {t}"))

    def _analysis(self, job_id, con, params, cancel):
        settings = config.load_settings()
        prov = providers.get(params.get("provider"), settings)
        prov.check_ready()

        def prog(done, total, totals):
            self._update(job_id, progress=done, total=total,
                         message=f"{done} / {total} · {totals['analysed']} analysed"
                                 + (f" · {totals['failed']} failed" if totals["failed"] else ""))
        return analysis.run(con, prov, settings, progress=prog, cancel=cancel, limit=params.get("limit"),
                            track_ids=params.get("track_ids"), force=bool(params.get("force")),
                            retry_failed=bool(params.get("retry_failed")),
                            log=lambda m: self._update(job_id, message=m))
