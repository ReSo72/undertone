// Build: describe a playlist, watch the setlist fill, reorder it, send it to Spotify.
import { post } from "../api.js";
import { autoDir, debounce, fmtDuration, h, icon, isRtlText, replace, svg } from "../dom.js";
import { t } from "../i18n.js";
import { cover } from "../covers.js";
import { coverJpegBase64, drawCover, moodName, reasonText, tape, topMoods } from "../moods.js";
import { openLabel, platformName } from "../sources.js";

const ROW = 64; // fixed row height: no layout shift, and the energy line maps 1:1 to rows
const KEY = "ml-draft";

function loadDraft() {
  try { return JSON.parse(sessionStorage.getItem(KEY)) || null; } catch { return null; }
}
function freshDraft() {
  return {
    prompt: "", size: 30, tracks: [], alternates: [], intent: null, name: "", description: "",
    isPublic: false, seed: 1, colors: [], dirty: false, created: null, source: "local", nameEdited: false, removed: [],
  };
}
// Read on every visit, not once per page load: Playlists > Rebuild and Delete data change it from outside.
let draft = freshDraft();
function saveDraft() {
  try { sessionStorage.setItem(KEY, JSON.stringify(draft)); } catch { /* quota */ }
}

const EXAMPLES = ["build.example1", "build.example2", "build.example3", "build.example4"];

export async function mount(root, ctx) {
  draft = { ...freshDraft(), ...(loadDraft() || {}) };
  draft.removed = draft.removed || [];
  const s = ctx.app.state;
  const analysed = s.counts.analyzed;
  let controller = null;
  let busy = false;
  let sizeTouched = false;
  let pending = null; // matches for a new prompt, held back while the user's own edits are on the sheet

  // ------------------------------------------------------------ elements
  const live = h("div", { class: "sr-only", "aria-live": "polite" });
  const promptEl = h("textarea", {
    id: "prompt", class: "prompt-input", rows: 2, maxlength: 600, value: draft.prompt,
    placeholder: t("build.placeholder"), "aria-describedby": "prompt-help",
  });
  const sizeEl = h("input", { id: "size", class: "input input-num", type: "number", min: 5, max: 100, value: draft.size, inputmode: "numeric" });
  const refineBtn = h("button", { type: "button", class: "btn btn-secondary", on: { click: refine } },
    icon("sparkle", 18), h("span", { class: "refine-long" }, t("build.refine", { provider: s.settings.provider_label })),
    h("span", { class: "refine-short" }, t("build.refine_short")));
  const intentEl = h("div", { class: "intent", "aria-live": "polite" });
  const candList = h("ul", { class: "cand-list", "aria-label": t("build.candidates") });
  const candCount = h("span", { class: "count num" });
  const rowsEl = h("ol", { class: "setlist-rows", "aria-label": t("build.setlist") });
  const energySvg = svg("svg", { class: "energy-line", "aria-hidden": "true", width: 40 });
  const sheetEmpty = h("div", { class: "sheet-empty" });
  const totalEl = h("span", { class: "num" });
  const nameEl = h("input", {
    class: "sheet-name", type: "text", maxlength: 100, value: draft.name,
    "aria-label": t("build.name_label"), placeholder: t("build.name_placeholder"),
    on: { input: () => { draft.name = nameEl.value; draft.nameEdited = true; saveDraft(); paintCover(); } },
  });
  const descEl = h("input", {
    class: "sheet-desc", type: "text", maxlength: 300, value: draft.description,
    "aria-label": t("build.desc_label"), placeholder: t("build.desc_placeholder"),
    on: { input: () => { draft.description = descEl.value; saveDraft(); } },
  });
  const canvas = h("canvas", { width: 640, height: 640, class: "cover-canvas", role: "img", "aria-label": t("build.cover_label") });
  const publicEl = h("input", { type: "checkbox", class: "switch-input", id: "pl-public", checked: draft.isPublic,
    on: { change: () => { draft.isPublic = publicEl.checked; saveDraft(); } } });
  const createLabel = h("span", {}, t("build.create"));
  const createBtn = h("button", { type: "button", class: "btn btn-primary btn-create", on: { click: create } }, createLabel);
  // Where the playlist goes: any connected platform that can create playlists, or a file.
  const destEl = h("select", { class: "input dest-select", id: "pl-dest", "aria-label": t("build.destination"),
    on: { change: () => { draft.destination = destEl.value; saveDraft(); matchEl.hidden = true; renderFoot(); } } });
  const matchBtn = h("button", { type: "button", class: "btn btn-ghost btn-sm on-paper", on: { click: () => checkMatches(false) } },
    icon("search", 16), h("span", {}, t("build.check_matches")));
  const matchEl = h("div", { class: "sheet-match", role: "status", hidden: true });
  const publicLabel = h("span", {}, t("build.public"));
  const publicField = h("label", { class: "switch", for: "pl-public" }, publicEl, h("span", { class: "switch-ui", "aria-hidden": "true" }),
    publicLabel);
  const createHint = h("p", { class: "small muted create-hint" });
  const resultEl = h("div", { class: "sheet-result", hidden: true });
  const sourceEl = h("p", { class: "small muted sheet-source" });
  const staleText = h("p", { class: "small" });
  const staleBar = h("div", { class: "sheet-stale", role: "status", hidden: true }, staleText,
    h("button", { type: "button", class: "btn btn-sm btn-secondary", on: { click: applyPending } }, t("build.replace_edited")));

  // ------------------------------------------------------------- layout
  const examples = h("div", { class: "examples", role: "group", "aria-label": t("build.examples") },
    EXAMPLES.map((k) => h("button", { type: "button", class: "chip", dir: "auto",
      on: { click: () => { promptEl.value = t(k); onPrompt(); promptEl.focus(); } } }, t(k))));

  const tabs = h("div", { class: "seg build-tabs", role: "tablist", "aria-label": t("build.view") });
  const tabSheet = h("button", { type: "button", role: "tab", class: "seg-btn", "aria-selected": "true", "aria-controls": "panel-sheet", id: "tab-sheet",
    on: { click: () => selectTab("sheet") } }, t("build.setlist"));
  const tabCands = h("button", { type: "button", role: "tab", class: "seg-btn", "aria-selected": "false", "aria-controls": "panel-cands", id: "tab-cands",
    on: { click: () => selectTab("cands") } }, t("build.candidates"));
  tabs.append(tabSheet, tabCands);

  const candPanel = h("section", { class: "panel cand-panel", id: "panel-cands", role: "tabpanel", "aria-labelledby": "tab-cands" },
    h("div", { class: "panel-head" }, h("h2", { class: "h3" }, t("build.candidates")), candCount),
    h("p", { class: "small muted" }, t("build.candidates_help")),
    candList);

  const sheet = h("section", { class: "sheet", id: "panel-sheet", role: "tabpanel", "aria-labelledby": "tab-sheet" },
    h("div", { class: "sheet-head" },
      h("div", { class: "sheet-titles" }, nameEl, descEl, sourceEl),
      h("div", { class: "sheet-cover" }, canvas,
        h("button", { type: "button", class: "btn btn-ghost btn-sm on-paper", "aria-label": t("build.shuffle_cover"), on: { click: () => { draft.seed += 1; saveDraft(); paintCover(); } } },
          icon("refresh", 16), h("span", {}, t("build.shuffle_cover"))))),
    staleBar,
    h("div", { class: "sheet-body" }, energySvg, rowsEl, sheetEmpty),
    h("div", { class: "sheet-foot" },
      h("div", { class: "sheet-total" }, h("span", { class: "small" }, t("build.total")), totalEl),
      h("label", { class: "field-inline dest-field", for: "pl-dest" }, h("span", { class: "small" }, t("build.destination")), destEl),
      publicField,
      createBtn),
    h("div", { class: "row gap wrap" }, matchBtn), matchEl,
    createHint, resultEl);

  root.append(
    h("div", { class: "page page-build" },
      h("header", { class: "page-head" },
        h("h1", { class: "display" }, t("build.title")),
        h("p", { class: "lede" }, t("build.lede"))),
      analysed === 0 ? h("div", { class: "notice" }, icon("alert", 18),
        h("p", {}, t("build.no_analysis")),
        h("a", { class: "btn btn-sm", href: "#/status" }, t("build.go_status"))) : null,
      h("div", { class: "prompt-card" },
        h("label", { class: "label", for: "prompt" }, t("build.prompt_label")),
        promptEl,
        h("p", { id: "prompt-help", class: "small muted" }, t("build.prompt_help")),
        h("div", { class: "prompt-row" },
          h("label", { class: "field-inline", for: "size" }, h("span", { class: "label" }, t("build.size")), sizeEl),
          refineBtn),
        intentEl,
        examples),
      tabs,
      h("div", { class: "build-grid" }, candPanel, sheet),
      live));

  [promptEl, nameEl, descEl].forEach(autoDir);
  promptEl.addEventListener("input", debounce(onPrompt, 320));
  promptEl.addEventListener("input", () => { if (/\d/.test(promptEl.value)) sizeTouched = false; });
  sizeEl.addEventListener("change", () => { sizeTouched = true; draft.size = clampSize(sizeEl.value); sizeEl.value = draft.size; onPrompt(); });

  function selectTab(which) {
    root.querySelector(".build-grid").dataset.tab = which;
    tabSheet.setAttribute("aria-selected", String(which === "sheet"));
    tabCands.setAttribute("aria-selected", String(which === "cands"));
  }
  selectTab("sheet");

  // -------------------------------------------------------------- preview
  function clampSize(v) { return Math.max(5, Math.min(100, parseInt(v, 10) || 30)); }

  async function onPrompt() {
    draft.prompt = promptEl.value;
    draft.size = clampSize(sizeEl.value);
    saveDraft();
    if (!draft.prompt.trim()) { draft.intent = null; renderIntent(); return; }
    if (controller) controller.abort();
    controller = new AbortController();
    try {
      const res = await post("/api/build/preview", { prompt: draft.prompt, size: sizeTouched ? draft.size : null }, { signal: controller.signal });
      draft.intent = res.intent;
      draft.size = res.intent.size;
      sizeEl.value = draft.size;
      draft.alternates = res.alternates;
      if (!draft.dirty || !draft.tracks.length) {
        useMatches(res);
      } else {
        // The sheet holds the user's own edits: keep them, and offer the new matches instead of overwriting.
        pending = res;
        staleText.textContent = t("build.edited_kept", { n: res.tracks.length });
        staleBar.hidden = false;
      }
      saveDraft();
      renderAll();
      live.textContent = t("build.live_count", { n: draft.tracks.length, m: res.matched });
    } catch (e) {
      if (e.name !== "AbortError") ctx.toast(ctx.errorText(e), "error");
    }
  }

  function useMatches(res) {
    draft.tracks = res.tracks;
    draft.colors = res.colors;
    draft.source = "local";
    draft.created = null;
    draft.dirty = false;
    draft.removed = [];
    if (!draft.nameEdited) { draft.name = res.name; nameEl.value = res.name; }
    pending = null;
    staleBar.hidden = true;
  }

  function applyPending() {
    if (!pending) return;
    const m = pending.matched;
    useMatches(pending);
    saveDraft();
    renderAll();
    live.textContent = t("build.live_count", { n: draft.tracks.length, m });
  }

  async function refine() {
    if (busy) return;
    if (!draft.prompt.trim()) { promptEl.focus(); ctx.toast(t("build.need_prompt"), "info"); return; }
    if (!ctx.app.state.provider_ready) {
      ctx.toast(t("build.provider_not_ready"), "error", { action: { label: t("nav.settings"), run: () => ctx.navigate("#/settings") } });
      return;
    }
    busy = true;
    refineBtn.disabled = true;
    refineBtn.classList.add("loading");
    rowsEl.classList.add("refining");
    live.textContent = t("build.refining");
    try {
      const res = await post("/api/build/refine", { prompt: draft.prompt, size: draft.size });
      const ids = new Set(res.tracks.map((x) => x.id));
      draft.alternates = [...draft.tracks.filter((x) => !ids.has(x.id)), ...draft.alternates.filter((x) => !ids.has(x.id))].slice(0, 60);
      draft.tracks = res.tracks;
      draft.colors = res.colors;
      draft.source = "ai";
      draft.dirty = false;
      pending = null;
      staleBar.hidden = true;
      draft.created = null;
      if (res.name && !draft.nameEdited) { draft.name = res.name; nameEl.value = res.name; }
      if (res.description && !draft.description) { draft.description = res.description; descEl.value = res.description; }
      saveDraft();
      renderAll();
      live.textContent = t("build.refined", { n: draft.tracks.length });
    } catch (e) {
      ctx.toast(ctx.errorText(e), "error");
    } finally {
      busy = false;
      refineBtn.disabled = false;
      refineBtn.classList.remove("loading");
      rowsEl.classList.remove("refining");
    }
  }

  // --------------------------------------------------------------- render
  function renderAll() {
    renderIntent();
    renderRows();
    renderCands();
    paintCover();
    renderFoot();
  }

  function renderIntent() {
    examples.hidden = !!draft.prompt.trim();
    const it = draft.intent;
    if (!it) { replace(intentEl); return; }
    const moods = Object.entries(it.moods || {}).sort((a, b) => b[1] - a[1]);
    replace(intentEl,
      h("span", { class: "intent-label small" }, t("build.reading")),
      moods.length ? moods.map(([m, w]) => tape(m, null, { small: true })) : h("span", { class: "small muted" }, t("build.no_mood_words")),
      it.languages.length ? h("span", { class: "pill" }, icon("globe", 14), it.languages.map((l) => t(`lang.${l}`, {}, l.toUpperCase())).join(" + ")) : null,
      it.themes.length ? h("span", { class: "pill" }, t("build.about", { words: it.themes.join(", ") })) : null,
      it.energy ? h("span", { class: "pill" }, it.energy < 3 ? t("build.energy_low") : t("build.energy_high")) : null);
  }

  function rowFor(tr, i) {
    const li = h("li", { class: "srow", dataset: { id: tr.id } });
    const handle = h("button", {
      type: "button", class: "srow-handle", "aria-label": t("build.move", { title: tr.title, pos: i + 1 }),
      "aria-describedby": "move-help",
      on: { keydown: (e) => onHandleKey(e, i), pointerdown: (e) => startDrag(e, li, i) },
    }, icon("grip", 18));
    const rtl = isRtlText(tr.title);
    li.append(
      handle,
      h("span", { class: "srow-num num", "aria-hidden": "true" }, String(i + 1)),
      cover(tr, 30),
      h("span", { class: "srow-main" },
        h("a", { class: "srow-title", href: `#/song/${tr.id}`, dir: rtl ? "rtl" : "auto" }, tr.title),
        h("span", { class: "srow-sub", dir: "auto" }, (tr.artists || []).join(", ")),
        tr.reasons && tr.reasons.length ? h("span", { class: "srow-why small" }, tr.reasons.slice(0, 2).map(reasonText).join(" · ")) : null),
      h("span", { class: "srow-dur num" }, fmtDuration(tr.duration_ms)),
      h("button", { type: "button", class: "icon-btn srow-x", "aria-label": t("build.remove", { title: tr.title }),
        on: { click: () => removeAt(i) } }, icon("close", 18)));
    return li;
  }

  function renderRows() {
    replace(rowsEl, draft.tracks.map(rowFor));
    sheetEmpty.hidden = draft.tracks.length > 0;
    // An empty setlist is still a numbered sheet: line 1 says what to do, 2-4 wait to be filled.
    replace(sheetEmpty,
      h("div", { class: "ghost-row" }, h("span", { class: "ghost-num num", "aria-hidden": "true" }, "1"),
        h("div", { class: "ghost-text" },
          h("p", { class: "sheet-empty-title" }, draft.prompt.trim() ? t("build.no_matches") : t("build.empty_title")),
          h("p", { class: "small" }, draft.prompt.trim() ? t("build.no_matches_help") : t("build.empty_help")))),
      [2, 3, 4].map((n) => h("div", { class: "ghost-row", "aria-hidden": "true" }, h("span", { class: "ghost-num num" }, String(n)))));
    drawEnergy();
    if (!root.querySelector("#move-help")) {
      root.append(h("p", { id: "move-help", class: "sr-only" }, t("build.move_help")));
    }
    sourceEl.textContent = draft.tracks.length
      ? (draft.source === "ai" ? t("build.source_ai", { provider: s.settings.provider_label }) : t("build.source_local"))
      : "";
  }

  function drawEnergy() {
    const n = draft.tracks.length;
    energySvg.setAttribute("height", String(Math.max(1, n * ROW)));
    energySvg.setAttribute("viewBox", `0 0 40 ${Math.max(1, n * ROW)}`);
    replace(energySvg);
    if (n < 2) return;
    const pts = draft.tracks.map((tr, i) => [6 + ((tr.energy || 3) - 1) * 7, i * ROW + ROW / 2]);
    energySvg.append(svg("polyline", { points: pts.map((p) => p.join(",")).join(" "), class: "energy-path" }));
    pts.forEach(([x, y]) => energySvg.append(svg("circle", { cx: x, cy: y, r: 3, class: "energy-dot" })));
  }

  function renderCands() {
    const inSet = new Set(draft.tracks.map((x) => x.id));
    const list = (draft.alternates || []).filter((x) => !inSet.has(x.id));
    candCount.textContent = String(list.length);
    if (!list.length) {
      replace(candList, h("li", { class: "empty small" }, draft.prompt.trim() ? t("build.no_candidates") : t("build.candidates_empty")));
      return;
    }
    const removed = new Set(draft.removed);
    replace(candList, list.slice(0, 40).map((c) => h("li", { class: ["cand", removed.has(c.id) && "is-removed"] },
      cover(c, 30),
      h("span", { class: "cand-main" },
        h("a", { class: "cand-title", href: `#/song/${c.id}`, dir: "auto" }, c.title),
        h("span", { class: "cand-sub small", dir: "auto" }, (c.artists || []).join(", ")),
        removed.has(c.id) ? h("span", { class: "removed-tag small" }, t("build.removed_tag")) : null,
        h("span", { class: "tape-row" }, topMoods(c.moods, 2, 2).map(([m, v]) => tape(m, v, { small: true })))),
      h("button", { type: "button", class: "icon-btn", "aria-label": t("build.add", { title: c.title }),
        on: { click: () => addTrack(c) } }, icon("plus", 18)))));
  }

  function destinations() {
    const srcs = (ctx.app.state.sources || []).filter((x) => x.create);
    return [...srcs.map((x) => ({ id: x.id, label: platformName(x.id), connected: x.connected })),
      { id: "m3u8", label: t("build.dest_m3u8"), connected: true, file: true },
      { id: "csv", label: t("build.dest_csv"), connected: true, file: true },
      { id: "transfer", label: t("build.dest_transfer"), connected: true, file: true, ext: "csv" }];
  }

  function renderDest() {
    const list = destinations();
    if (!draft.destination || !list.some((d) => d.id === draft.destination)) {
      draft.destination = (list.find((d) => d.connected && !d.file) || list.find((d) => d.id === "csv")).id;
    }
    replace(destEl, list.map((d) => h("option", { value: d.id, selected: d.id === draft.destination },
      d.connected ? d.label : t("build.dest_not_connected", { platform: d.label }))));
  }

  function renderFoot() {
    renderDest();
    const ms = draft.tracks.reduce((a, x) => a + (x.duration_ms || 0), 0);
    totalEl.textContent = `${draft.tracks.length} ${t("build.of_target", { n: draft.size })} · ${fmtDuration(ms)}`;
    totalEl.classList.toggle("under", draft.tracks.length < draft.size);
    const dest = destinations().find((d) => d.id === draft.destination);
    const isFile = !!dest.file;
    createLabel.textContent = isFile ? t("build.download", { format: dest.id === "transfer" ? t("build.transfer_short") : dest.id.toUpperCase() }) : t("build.create_on", { platform: dest.label });
    publicField.hidden = isFile || draft.destination === "apple";
    publicLabel.textContent = draft.destination === "tidal" ? t("build.public_tidal") : t("build.public");
    matchBtn.hidden = !draft.tracks.length;
    createBtn.disabled = !dest.connected || !draft.tracks.length || busy;
    // The disabled button says why, and the reason is the way to fix it.
    if (!dest.connected) replace(createHint, h("a", { class: "link-arrow", href: draft.destination === "spotify" ? "#/settings?s=spotify" : "#/settings?s=sources" },
      t("build.hint_connect", { platform: dest.label }), icon("chevron", 14)));
    else replace(createHint, !draft.tracks.length ? t("build.hint_empty") : draft.destination === "transfer" ? t("build.hint_transfer") : "");
    if (draft.created) showResult(draft.created); else resultEl.hidden = true;
  }

  async function paintCover() {
    const moods = draft.colors && draft.colors.length ? draft.colors : ["calm"];
    await drawCover(canvas, { name: draft.name || "", moods, seed: draft.seed });
  }

  // ------------------------------------------------------------ editing
  function touch() { draft.dirty = true; draft.created = null; draft.colors = colorsOf(draft.tracks); saveDraft(); }
  function colorsOf(tracks) {
    const tot = {};
    tracks.forEach((x) => Object.entries(x.moods || {}).forEach(([m, v]) => { tot[m] = (tot[m] || 0) + v; }));
    return Object.entries(tot).filter(([, v]) => v > 0).sort((a, b) => b[1] - a[1]).slice(0, 4).map(([m]) => m);
  }

  function removeAt(i) {
    const [gone] = draft.tracks.splice(i, 1);
    draft.alternates = [gone, ...(draft.alternates || [])];
    draft.removed = [...new Set([gone.id, ...draft.removed])];
    touch();
    renderRows(); renderCands(); renderFoot(); paintCover();
    live.textContent = t("build.removed", { title: gone.title });
    const next = rowsEl.querySelectorAll(".srow-handle")[Math.min(i, draft.tracks.length - 1)];
    if (next) next.focus();
  }

  function addTrack(c) {
    draft.tracks.push(c);
    draft.alternates = draft.alternates.filter((x) => x.id !== c.id);
    draft.removed = draft.removed.filter((x) => x !== c.id);
    touch();
    renderRows(); renderCands(); renderFoot(); paintCover();
    live.textContent = t("build.added", { title: c.title, pos: draft.tracks.length });
  }

  function move(from, to) {
    if (to < 0 || to >= draft.tracks.length || from === to) return;
    const [x] = draft.tracks.splice(from, 1);
    draft.tracks.splice(to, 0, x);
    touch();
    renderRows(); renderFoot();
    live.textContent = t("build.moved", { title: x.title, pos: to + 1 });
  }

  function onHandleKey(e, i) {
    const keys = { ArrowUp: -1, ArrowDown: 1, Home: -i, End: draft.tracks.length - 1 - i };
    if (!(e.key in keys)) return;
    e.preventDefault();
    const to = i + keys[e.key];
    move(i, to);
    const h2 = rowsEl.querySelectorAll(".srow-handle")[Math.max(0, Math.min(to, draft.tracks.length - 1))];
    if (h2) h2.focus();
  }

  // Pointer drag on the handle (mouse, touch and pen). Rows have a fixed height.
  function startDrag(e, li, from) {
    if (e.button !== 0) return;
    e.preventDefault();
    const handle = e.currentTarget;
    handle.setPointerCapture(e.pointerId);
    const startY = e.clientY;
    let to = from;
    li.classList.add("dragging");
    const rows = [...rowsEl.children];
    const onMove = (ev) => {
      const dy = ev.clientY - startY;
      li.style.setProperty("--dy", `${dy}px`);
      to = Math.max(0, Math.min(draft.tracks.length - 1, from + Math.round(dy / ROW)));
      rows.forEach((r, idx) => {
        if (r === li) return;
        let shift = 0;
        if (from < to && idx > from && idx <= to) shift = -ROW;
        if (from > to && idx < from && idx >= to) shift = ROW;
        r.style.setProperty("--dy", `${shift}px`);
      });
    };
    const onUp = () => {
      handle.removeEventListener("pointermove", onMove);
      handle.removeEventListener("pointerup", onUp);
      handle.removeEventListener("pointercancel", onUp);
      rows.forEach((r) => r.style.removeProperty("--dy"));
      li.classList.remove("dragging");
      if (to !== from) move(from, to);
      const hd = rowsEl.querySelectorAll(".srow-handle")[to];
      if (hd) hd.focus({ preventScroll: true });
    };
    handle.addEventListener("pointermove", onMove);
    handle.addEventListener("pointerup", onUp);
    handle.addEventListener("pointercancel", onUp);
  }

  // -------------------------------------------------- matching / export
  async function checkMatches(retry = false) {
    matchBtn.disabled = true;
    matchBtn.classList.add("loading");
    try {
      const res = await post("/api/playlists/match", { destination: draft.destination, track_ids: draft.tracks.map((x) => x.id),
        retry_unmatched: retry === true });
      const dest = destinations().find((d) => d.id === draft.destination);
      const quota = res.quota && !res.quota.fits ? h("p", { class: "small notice-inline" },
        t("build.quota_short", { need: res.quota.units_needed, left: res.quota.units_left })) : null;
      matchEl.hidden = false;
      replace(matchEl,
        h("p", { class: "sheet-match-title" }, t("build.matched", { n: res.matched.length, total: draft.tracks.length, platform: dest.label })),
        res.unmatched.length ? h("details", {},
          h("summary", {}, t("build.unmatched", { n: res.unmatched.length })),
          h("ul", { class: "plain-list small" }, res.unmatched.map((u) => h("li", { dir: "auto" },
            `${u.title || u.id} — ${(u.artists || []).join(", ")}`, h("span", { class: "muted" }, ` (${t(`build.reason.${u.reason}`, {}, u.reason)})`))))) : null,
        res.unmatched.some((u) => u.reason === "not_found") ? h("button", { type: "button", class: "btn btn-ghost btn-sm on-paper",
          on: { click: () => checkMatches(true) } }, icon("refresh", 14), h("span", {}, t("build.search_again"))) : null,
        quota);
    } catch (e) { ctx.toast(ctx.errorText(e), "error"); }
    finally { matchBtn.disabled = false; matchBtn.classList.remove("loading"); }
  }

  function cookie(name) {
    const m = document.cookie.match(new RegExp(`(?:^|; )${name}=([^;]*)`));
    return m ? decodeURIComponent(m[1]) : "";
  }

  async function download(format, name) {
    const r = await fetch("/api/playlists/export", {
      method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": cookie("ml_csrf") },
      body: JSON.stringify({ format, name, track_ids: draft.tracks.map((x) => x.id) }),
    });
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || `HTTP ${r.status}`);
    const blob = await r.blob();
    const a = h("a", { href: URL.createObjectURL(blob), download: format === "transfer" ? `${name} (transfer).csv` : `${name}.${format}` });
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 4000);
    const missing = +(r.headers.get("X-Undertone-Missing") || 0);
    ctx.toast(missing ? t("build.downloaded_missing", { n: missing }) : t("build.downloaded"), missing ? "info" : "success");
  }

  // ------------------------------------------------------------- create
  async function create() {
    if (!draft.tracks.length) return;
    const name = (draft.name || "").trim();
    if (!name) { nameEl.focus(); ctx.toast(t("build.need_name"), "info"); return; }
    if (["m3u8", "csv", "transfer"].includes(draft.destination)) {
      try { await download(draft.destination, name); } catch (e) { ctx.toast(ctx.errorText(e), "error"); }
      return;
    }
    busy = true;
    createBtn.disabled = true;
    createBtn.classList.add("loading");
    try {
      await paintCover();
      const res = await post("/api/playlists", {
        name, description: draft.description || t("build.default_desc"), track_ids: draft.tracks.map((x) => x.id),
        public: draft.isPublic, cover_jpeg: coverJpegBase64(canvas), prompt: draft.prompt, colors: draft.colors,
        destination: draft.destination,
      });
      if (res.unmatched && res.unmatched.length) ctx.toast(t("build.created_unmatched", { n: res.unmatched.length }), "info", { timeout: 8000 });
      draft.created = res;
      saveDraft();
      showResult(res);
      ctx.toast(t("build.created", { name }), "success");
      if (res.cover_error) ctx.toast(t("build.cover_failed", { reason: res.cover_error }), "info");
      if (res.warning) ctx.toast(res.warning, "info", { timeout: 9000 });
      ctx.refreshState();
    } catch (e) {
      if (e.code === "spotify_auth") ctx.toast(t("build.hint_signin"), "error", { action: { label: t("nav.settings"), run: () => ctx.navigate("#/settings") } });
      else ctx.toast(ctx.errorText(e), "error");
    } finally {
      busy = false;
      createBtn.classList.remove("loading");
      renderFoot();
    }
  }

  function showResult(res) {
    resultEl.hidden = false;
    replace(resultEl,
      h("p", { class: "sheet-result-title" }, icon("check", 18), h("span", {}, t("build.created_short", { n: res.tracks_added }))),
      h("div", { class: "row gap" },
        h("a", { class: ["btn", (res.destination || "spotify") === "spotify" ? "btn-spotify" : "btn-secondary"], href: res.url, target: "_blank", rel: "noopener noreferrer" },
          h("span", {}, openLabel(res.destination || "spotify")), icon("external", 16)),
        h("button", { type: "button", class: "btn btn-ghost on-paper", on: { click: reset } }, t("build.new"))));
  }

  function reset() {
    Object.assign(draft, { prompt: "", tracks: [], alternates: [], intent: null, name: "", description: "",
      dirty: false, created: null, colors: [], nameEdited: false, source: "local", removed: [] });
    saveDraft();
    pending = null;
    staleBar.hidden = true;
    promptEl.value = ""; nameEl.value = ""; descEl.value = "";
    renderAll();
    promptEl.focus();
  }

  renderAll();
  if (draft.prompt && !draft.tracks.length) onPrompt();
  return () => { if (controller) controller.abort(); };
}

export { moodName };
