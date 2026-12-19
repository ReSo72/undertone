// Status: library coverage dashboard + job queue (sync, lyrics, analysis).
import { get, post } from "../api.js";
import { h, icon, replace } from "../dom.js";
import { fmtDate, fmtNum, t } from "../i18n.js";
import { COLORS, MOODS, moodName } from "../moods.js";

export async function mount(root, ctx) {
  const st = ctx.app.state;
  const coverage = h("section", { class: "panel coverage-panel", "aria-labelledby": "cov-h" });
  const jobsBox = h("div", { class: "job-tiles" });
  const history = h("ul", { class: "job-history" });
  const moodsBox = h("section", { class: "panel", "aria-labelledby": "moods-h" });
  const estimateBox = h("div", { class: "estimate", "aria-live": "polite" });

  root.append(h("div", { class: "page page-status" },
    h("header", { class: "page-head" }, h("h1", { class: "display" }, t("status.title")), h("p", { class: "lede" }, t("status.lede"))),
    h("div", { class: "status-grid" }, coverage, moodsBox),
    h("section", { "aria-labelledby": "jobs-h" },
      h("h2", { class: "h2", id: "jobs-h" }, t("status.jobs")), jobsBox),
    h("section", { class: "panel", "aria-labelledby": "hist-h" },
      h("h2", { class: "h3", id: "hist-h" }, t("status.history")), history)));

  function renderCoverage() {
    const c = ctx.app.state.counts;
    const total = c.liked_songs || 0;
    const found = c.lyrics.found || 0, inst = c.lyrics.instrumental || 0;
    const missing = (c.lyrics.not_found || 0) + (c.lyrics.error || 0);
    const notFetched = c.lyrics.not_fetched || 0;
    const pct = (n) => (total ? Math.round((n / total) * 100) : 0);
    replace(coverage,
      h("h2", { class: "h3", id: "cov-h" }, t("status.coverage")),
      h("p", { class: "big-num num" }, fmtNum(total), h("span", { class: "big-num-label" }, t("status.liked_songs"))),
      stackBar(t("status.lyrics"), total, [
        [found, "var(--ok)", t("status.lyrics_found_n", { n: fmtNum(found) })],
        [inst, "var(--ink-3)", t("status.instrumental_n", { n: fmtNum(inst) })],
        [missing, "var(--warn)", t("status.missing_n", { n: fmtNum(missing) })],
        [notFetched, "var(--line)", t("status.not_fetched_n", { n: fmtNum(notFetched) })]]),
      stackBar(t("status.analysis"), total, [
        [c.basis.lyrics || 0, "var(--spike)", t("basis.lyrics_n", { n: fmtNum(c.basis.lyrics || 0) })],
        [c.basis.knowledge || 0, "var(--ok)", t("basis.knowledge_n", { n: fmtNum(c.basis.knowledge || 0) })],
        [c.basis.metadata || 0, "var(--ink-3)", t("basis.metadata_n", { n: fmtNum(c.basis.metadata || 0) })],
        [c.unanalyzed, "var(--line)", t("status.unanalysed_n", { n: fmtNum(c.unanalyzed) })]]),
      h("div", { class: "kv" },
        h("div", {}, h("span", { class: "small muted" }, t("status.lyrics_found")), h("strong", { class: "num" }, `${pct(found + inst)}%`)),
        h("div", {}, h("span", { class: "small muted" }, t("status.analysed")), h("strong", { class: "num" }, `${pct(c.analyzed)}%`)),
        h("div", {}, h("span", { class: "small muted" }, t("status.playlists_made")), h("strong", { class: "num" }, fmtNum(c.playlists)))),
      Object.keys(c.primary_languages).length ? h("div", { class: "field" }, h("span", { class: "label" }, t("status.languages")),
        h("div", { class: "chips" }, Object.entries(c.primary_languages).slice(0, 8).map(([l, n]) =>
          h("span", { class: "chip chip-static" }, t(`lang.${l}`, {}, l.toUpperCase()), h("span", { class: "chip-n num" }, fmtNum(n)))))) : null);
  }

  function stackBar(label, total, parts) {
    return h("div", { class: "stack" },
      h("span", { class: "label" }, label),
      h("div", { class: "stack-bar", role: "img", "aria-label": `${label}: ${parts.filter((p) => p[0]).map((p) => p[2]).join(", ")}` },
        parts.filter((p) => p[0] > 0).map(([n, color]) => h("span", { class: "stack-seg", style: { "--w": `${total ? (n / total) * 100 : 0}%`, "--c": color } }))),
      h("ul", { class: "stack-legend small" }, parts.filter((p) => p[0] > 0).map(([, color, text]) =>
        h("li", {}, h("span", { class: "dot", style: { "--tape": color } }), text))));
  }

  async function renderMoods() {
    const f = await get("/api/facets").catch(() => null);
    if (!f) return;
    const max = Math.max(1, ...Object.values(f.moods));
    replace(moodsBox,
      h("h2", { class: "h3", id: "moods-h" }, t("status.moods")),
      h("p", { class: "small muted" }, t("status.moods_help")),
      h("ul", { class: "mood-dist" }, MOODS.map((m) => [m, f.moods[m] || 0]).sort((a, b) => b[1] - a[1]).map(([m, n]) =>
        h("li", {}, h("span", { class: "mood-dist-name" }, moodName(m)),
          h("span", { class: "mood-dist-bar" }, h("span", { style: { "--w": `${(n / max) * 100}%`, "--tape": COLORS[m] } })),
          h("span", { class: "num small" }, fmtNum(n))))));
  }

  // ---------------------------------------------------------------- jobs
  const tiles = {
    sync: { icon: "refresh", action: (full) => ctx.startJob("sync", { full }) },
    lyrics: { icon: "lyrics", action: (retry) => ctx.startJob("lyrics", { retry_missing: retry }) },
    analysis: { icon: "sparkle", action: () => ctx.startJob("analysis") },
    art: { icon: "globe", action: () => ctx.startJob("art") },
  };

  // A range, because retries and repair passes cost extra: "$0.04 to $0.05".
  function costText(lo, hi) {
    const f = (v) => (v < 0.01 ? "<0.01" : v.toFixed(2));
    return hi && f(hi) !== f(lo) ? t("status.cost_range", { lo: f(lo), hi: f(hi) }) : t("status.cost", { usd: f(lo) });
  }

  async function loadEstimate() {
    replace(estimateBox, h("p", { class: "small muted" }, t("status.estimating")));
    try {
      const e = await post("/api/analysis/estimate", {});
      const cost = e.cost_usd === null || e.cost_usd === undefined
        ? (e.provider === "claude_code" ? t("status.cost_claude_code") : t("status.cost_unknown"))
        : (e.cost_usd === 0 ? t("status.cost_free") : costText(e.cost_usd, e.cost_usd_high));
      replace(estimateBox,
        h("p", {}, t("status.estimate", { n: fmtNum(e.tracks), batches: fmtNum(e.batches), input: fmtNum(e.input_tokens), output: fmtNum(e.output_tokens) })),
        h("p", { class: "estimate-cost" }, cost, e.model ? h("span", { class: "small muted" }, " · ", h("span", { class: "estimate-model" }, e.model)) : null),
        e.skipped_no_lyrics ? h("p", { class: "small muted" }, t("status.skipped_no_lyrics", { n: fmtNum(e.skipped_no_lyrics) })) : null,
        e.lyrics_not_fetched ? h("p", { class: "small muted" }, t("status.fetch_lyrics_first", { n: fmtNum(e.lyrics_not_fetched) })) : null,
        e.gave_up ? h("div", { class: "gave-up" },
          h("p", { class: "small notice-inline" }, t("status.gave_up", { n: fmtNum(e.gave_up) })),
          h("button", { type: "button", class: "btn btn-ghost btn-sm", disabled: !ctx.app.state.provider_ready,
            on: { click: (ev) => { ev.currentTarget.disabled = true; ctx.startJob("analysis", { retry_failed: true }).catch((err) => ctx.toast(ctx.errorText(err), "error")); } } },
          icon("refresh", 14), h("span", {}, t("status.retry_failed")))) : null,
        h("p", { class: "small muted" }, t("status.estimate_note")));
    } catch (err) { replace(estimateBox, h("p", { class: "small" }, ctx.errorText(err))); }
  }

  function tile(kind, jobs) {
    const job = jobs.find((j) => j.kind === kind);
    const running = job && job.status === "running";
    const pct = running && job.total ? Math.round((job.progress / job.total) * 100) : null;
    const s = ctx.app.state;
    const disabled = (kind === "art" && s.settings.covers && s.settings.covers.enabled === false) || (kind === "sync" && !s.logged_in) || (kind === "analysis" && (!s.provider_ready || s.settings.provider === "claude_code"));
    const main = h("button", { type: "button", class: "btn btn-secondary", disabled: running || disabled,
      on: { click: async (e) => {
        const b = e.currentTarget;
        b.disabled = true;
        try { await tiles[kind].action(false); } catch (err) { ctx.toast(ctx.errorText(err), "error"); b.disabled = false; }
      } } }, t(`job.start.${kind}`));
    const extra = kind === "sync"
      ? h("button", { type: "button", class: "btn btn-ghost btn-sm", disabled: running || disabled, on: { click: () => tiles.sync.action(true).catch((err) => ctx.toast(ctx.errorText(err), "error")) } }, t("job.full_sync"))
      : kind === "lyrics"
        ? h("button", { type: "button", class: "btn btn-ghost btn-sm", disabled: running, on: { click: () => tiles.lyrics.action(true).catch((err) => ctx.toast(ctx.errorText(err), "error")) } }, t("job.retry_missing"))
        : null;
    return h("article", { class: ["job-tile", running && "running"], "aria-labelledby": `job-${kind}` },
      h("div", { class: "job-head" }, icon(tiles[kind].icon, 22), h("h3", { class: "h3", id: `job-${kind}` }, t(`job.kind.${kind}`))),
      h("p", { class: "small muted" }, t(`job.desc.${kind}`)),
      kind === "analysis" ? estimateBox : null,
      disabled && !running ? (s.settings.provider === "claude_code" && kind === "analysis"
        ? h("p", { class: "small notice-inline" }, t("job.claude_code_hint"))
        : h("a", { class: "small notice-inline link-arrow", href: kind === "sync" ? "#/settings?s=spotify" : kind === "art" ? "#/settings?s=analysis" : "#/settings?s=ai" },
          kind === "sync" ? t("job.need_signin") : kind === "art" ? t("settings.covers") : t("job.need_provider"), icon("chevron", 14))) : null,
      running
        ? h("div", { class: "job-progress" },
          h("div", { class: "progress", role: "progressbar", "aria-label": t(`job.kind.${kind}`), "aria-valuemin": 0, "aria-valuemax": job.total || 100,
            "aria-valuenow": job.progress || 0, "aria-valuetext": job.message || "" },
          h("span", { class: ["progress-fill", pct === null && "indeterminate"], style: { "--pct": `${pct ?? 30}%` } })),
          h("p", { class: "small num" }, job.message || t("job.working")),
          h("button", { type: "button", class: "btn btn-ghost btn-sm", on: { click: () => post(`/api/jobs/${job.id}/cancel`).then(() => ctx.toast(t("job.cancelling"), "info")) } }, icon("pause", 14), h("span", {}, t("job.cancel"))))
        : h("div", { class: "row gap wrap" }, main, extra,
          job ? h("span", { class: "small muted" }, t(`job.status.${job.status}`), job.message ? ` · ${job.message}` : "") : null),
      kind === "analysis" && s.settings.provider === "claude_code" ? claudeCode() : null);
  }

  function claudeCode() {
    return h("div", { class: "cc-box" },
      h("p", { class: "small" }, t("job.cc_help")),
      h("div", { class: "row gap wrap" },
        h("button", { type: "button", class: "btn btn-ghost btn-sm", on: { click: async () => {
          try { const r = await post("/api/claude-code/export", {}); ctx.toast(t("job.cc_exported", { n: r.pending, b: r.batches.length }), "success"); }
          catch (e) { ctx.toast(ctx.errorText(e), "error"); }
        } } }, t("job.cc_export")),
        h("button", { type: "button", class: "btn btn-ghost btn-sm", on: { click: async () => {
          try { const r = await post("/api/claude-code/import", {}); ctx.toast(t("job.cc_imported", { n: r.imported, left: r.unanalysed }), "success"); ctx.refreshState().then(renderCoverage); }
          catch (e) { ctx.toast(ctx.errorText(e), "error"); }
        } } }, t("job.cc_import"))));
  }

  let lastRunning = null;
  let lastShape = null;
  function renderJobs(jobs) {
    const runningKey = jobs.filter((j) => j.status === "running").map((j) => `${j.id}:${j.progress}`).join(",");
    const shape = jobs.slice(0, 12).map((j) => `${j.id}:${j.status}`).join(",") + `|${ctx.app.state.provider_ready}|${ctx.app.state.logged_in}`;
    if (shape === lastShape) {
      // Only progress moved: update in place so keyboard focus (e.g. on Cancel) is kept.
      jobs.filter((j) => j.status === "running").forEach((j) => {
        const tileEl = jobsBox.querySelector(`[aria-labelledby="job-${j.kind}"]`);
        if (!tileEl) return;
        const bar = tileEl.querySelector(".progress");
        const fill = tileEl.querySelector(".progress-fill");
        const msg = tileEl.querySelector(".job-progress p");
        const pct = j.total ? Math.round((j.progress / j.total) * 100) : null;
        if (bar) { bar.setAttribute("aria-valuenow", j.progress || 0); bar.setAttribute("aria-valuemax", j.total || 100); bar.setAttribute("aria-valuetext", j.message || ""); }
        if (fill) { fill.style.setProperty("--pct", `${pct ?? 30}%`); fill.classList.toggle("indeterminate", pct === null); }
        if (msg) msg.textContent = j.message || t("job.working");
      });
      lastRunning = runningKey;
      return;
    }
    lastShape = shape;
    replace(jobsBox, ["sync", "lyrics", "analysis", "art"].map((k) => tile(k, jobs)));
    replace(history, jobs.length ? jobs.slice(0, 12).map((j) => h("li", { class: "job-row" },
      h("span", { class: ["badge", `badge-${j.status}`] }, t(`job.status.${j.status}`)),
      h("span", {}, t(`job.kind.${j.kind}`)),
      h("span", { class: "small muted job-msg" }, j.error || j.message || ""),
      h("span", { class: "small muted num" }, fmtDate(j.created_at * 1000, true)),
      ["interrupted", "cancelled", "failed"].includes(j.status)
        ? h("button", { type: "button", class: "btn btn-ghost btn-sm", on: { click: () => post(`/api/jobs/${j.id}/resume`).then(() => ctx.toast(t("job.resumed"), "info")).catch((e) => ctx.toast(ctx.errorText(e), "error")) } }, t("job.resume"))
        : h("span"))) : h("li", { class: "small muted" }, t("status.no_jobs")));
    if (lastRunning && !runningKey) { ctx.refreshState().then(() => { renderCoverage(); renderMoods(); loadEstimate(); }); }
    lastRunning = runningKey;
  }

  renderCoverage();
  renderMoods();
  const off = ctx.onJobs(renderJobs);
  loadEstimate();
  return () => off();
}
