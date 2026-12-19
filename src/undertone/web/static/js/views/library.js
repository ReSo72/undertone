// Library: search and filter the analysed library.
import { get } from "../api.js";
import { autoDir, debounce, fmtDuration, h, icon, replace } from "../dom.js";
import { t } from "../i18n.js";
import { cover } from "../covers.js";
import { COLORS, energyPips, MOODS, moodName, tapeRow } from "../moods.js";
import { platformName, sourceBadges } from "../sources.js";

const PAGE = 60;
const filters = { q: "", lang: [], src: [], moods: {}, any: false, energy_min: 1, energy_max: 5, theme: "", status: "", sort: "added" };
let scrollMemo = 0;

export async function mount(root, ctx) {
  let offset = 0;
  let total = 0;
  let controller = null;
  const facets = await get("/api/facets").catch(() => ({ languages: [], themes: [], moods: {} }));

  const results = h("div", { class: "lib-results", "aria-live": "polite", "aria-busy": "false" });
  const countEl = h("p", { class: "small muted lib-count", role: "status" });
  const moreBtn = h("button", { type: "button", class: "btn btn-ghost lib-more", hidden: true, on: { click: () => load(true) } }, t("library.more"));

  const search = h("input", { class: "input search-input", type: "search", id: "lib-q", value: filters.q,
    placeholder: t("library.search_placeholder"), "aria-label": t("library.search") });
  autoDir(search);
  search.addEventListener("input", debounce(() => { filters.q = search.value; load(); }, 250));

  // language chips (toggle buttons)
  const langGroup = h("div", { class: "chips", role: "group", "aria-label": t("library.languages") },
    facets.languages.slice(0, 10).map(([code, n]) => {
      const b = h("button", { type: "button", class: "chip", "aria-pressed": String(filters.lang.includes(code)),
        on: { click: () => {
          const on = !filters.lang.includes(code);
          filters.lang = on ? [...filters.lang, code] : filters.lang.filter((x) => x !== code);
          b.setAttribute("aria-pressed", String(on));
          load();
        } } }, t(`lang.${code}`, {}, code.toUpperCase()), h("span", { class: "chip-n num" }, String(n)));
      return b;
    }));

  // platform chips (only when songs come from more than one place)
  const srcFacets = facets.sources || [];
  const srcGroup = srcFacets.length > 1 ? h("div", { class: "chips", role: "group", "aria-label": t("library.platforms") },
    srcFacets.map(([sid, n]) => {
      const b = h("button", { type: "button", class: "chip", "aria-pressed": String(filters.src.includes(sid)),
        on: { click: () => {
          const on = !filters.src.includes(sid);
          filters.src = on ? [...filters.src, sid] : filters.src.filter((x) => x !== sid);
          b.setAttribute("aria-pressed", String(on));
          load();
        } } }, platformName(sid), h("span", { class: "chip-n num" }, String(n)));
      return b;
    })) : null;

  // mood sliders: minimum level per mood, fixed 0-3 scale
  const moodRows = MOODS.map((m) => {
    const id = `mf-${m}`;
    const out = h("output", { class: "num mood-filter-val", for: id }, String(filters.moods[m] || 0));
    const input = h("input", { type: "range", min: 0, max: 3, step: 1, id, value: filters.moods[m] || 0, class: "range",
      style: { "--tape": COLORS[m], "--fill": `${((filters.moods[m] || 0) / 3) * 100}%` }, "aria-valuetext": `${moodName(m)} ≥ ${filters.moods[m] || 0}` });
    input.addEventListener("input", () => {
      const v = parseInt(input.value, 10);
      input.style.setProperty("--fill", `${(v / 3) * 100}%`);
      out.textContent = String(v);
      input.setAttribute("aria-valuetext", `${moodName(m)} ≥ ${v}`);
      if (v) filters.moods[m] = v; else delete filters.moods[m];
      moodSummary();
      loadSoon();
    });
    return h("div", { class: "mood-filter" },
      h("label", { for: id, class: "mood-filter-name" }, h("span", { class: "dot", style: { "--tape": COLORS[m] } }), moodName(m)),
      input, out);
  });
  const anyEl = h("input", { type: "checkbox", id: "mf-any", checked: filters.any, on: { change: () => { filters.any = anyEl.checked; load(); } } });
  const moodSum = h("span", { class: "small muted" });
  function moodSummary() {
    const n = Object.keys(filters.moods).length;
    moodSum.textContent = n ? t("library.moods_active", { n }) : t("library.moods_none");
  }
  moodSummary();
  const loadSoon = debounce(() => load(), 200);

  const eMin = h("select", { class: "input", id: "e-min", "aria-label": t("library.energy_from") },
    [1, 2, 3, 4, 5].map((v) => h("option", { value: v, selected: v === filters.energy_min }, String(v))));
  const eMax = h("select", { class: "input", id: "e-max", "aria-label": t("library.energy_to") },
    [1, 2, 3, 4, 5].map((v) => h("option", { value: v, selected: v === filters.energy_max }, String(v))));
  [eMin, eMax].forEach((el) => el.addEventListener("change", () => {
    filters.energy_min = Math.min(+eMin.value, +eMax.value);
    filters.energy_max = Math.max(+eMin.value, +eMax.value);
    eMin.value = filters.energy_min; // show the range that is applied, never "4 to 2"
    eMax.value = filters.energy_max;
    load();
  }));
  const themeEl = h("input", { class: "input", type: "text", id: "lib-theme", list: "theme-list", value: filters.theme,
    placeholder: t("library.theme_placeholder") });
  autoDir(themeEl);
  themeEl.addEventListener("input", debounce(() => { filters.theme = themeEl.value; load(); }, 300));
  const themeList = h("datalist", { id: "theme-list" }, facets.themes.map(([th]) => h("option", { value: th })));
  const statusEl = h("select", { class: "input", id: "lib-status" },
    ["", "analysed", "unanalysed", "no_lyrics", "edited"].map((v) => h("option", { value: v, selected: v === filters.status }, t(`library.status_${v || "all"}`))));
  statusEl.addEventListener("change", () => { filters.status = statusEl.value; load(); });
  const sortEl = h("select", { class: "input", id: "lib-sort" },
    ["added", "title", "artist", "energy", "match"].map((v) => h("option", { value: v, selected: v === filters.sort }, t(`library.sort_${v}`))));
  sortEl.addEventListener("change", () => { filters.sort = sortEl.value; load(); });

  const makeReset = (cls = "btn btn-ghost btn-sm") => h("button", { type: "button", class: cls, on: { click: () => {
    Object.assign(filters, { q: "", lang: [], src: [], moods: {}, any: false, energy_min: 1, energy_max: 5, theme: "", status: "", sort: "added" });
    ctx.navigate("#/library");
  } } }, t("library.reset"));
  const resetBtn = makeReset();

  const filterPanel = h("aside", { class: "filters", id: "filters", "aria-label": t("library.filters") },
    h("div", { class: "filters-head" }, h("h2", { class: "h3" }, t("library.filters")), resetBtn,
      h("button", { type: "button", class: "icon-btn filters-close", "aria-label": t("action.close"), on: { click: () => toggleFilters(false) } }, icon("close", 18))),
    srcGroup ? h("div", { class: "field" }, h("span", { class: "label" }, t("library.platforms")), srcGroup) : null,
    h("div", { class: "field" }, h("span", { class: "label" }, t("library.languages")), langGroup),
    h("fieldset", { class: "field mood-filters" },
      h("legend", { class: "label" }, t("library.moods"), " ", moodSum),
      moodRows,
      h("label", { class: "check", for: "mf-any" }, anyEl, h("span", {}, t("library.any_mood")))),
    h("div", { class: "field" }, h("span", { class: "label", id: "e-lbl" }, t("library.energy")),
      h("div", { class: "row gap", role: "group", "aria-labelledby": "e-lbl" }, eMin, h("span", { "aria-hidden": "true" }, "–"), eMax)),
    h("label", { class: "field", for: "lib-theme" }, h("span", { class: "label" }, t("library.theme")), themeEl, themeList),
    h("label", { class: "field", for: "lib-status" }, h("span", { class: "label" }, t("library.status")), statusEl),
    h("label", { class: "field", for: "lib-sort" }, h("span", { class: "label" }, t("library.sort")), sortEl));

  const filterToggle = h("button", { type: "button", class: "btn btn-ghost filters-toggle", "aria-controls": "filters", "aria-expanded": "false",
    on: { click: () => toggleFilters() } }, icon("filter", 18), h("span", {}, t("library.filters")));
  // Phone drawer: a scrim behind it, Escape or the scrim closes it, and the foot button shows the live count.
  const scrim = h("div", { class: "filters-scrim", "aria-hidden": "true", on: { click: () => toggleFilters(false) } });
  const showBtn = h("button", { type: "button", class: "btn btn-primary", on: { click: () => toggleFilters(false) } }, t("library.show_n", { n: 0 }));
  filterPanel.append(h("div", { class: "filters-foot" }, showBtn));
  function toggleFilters(force) {
    const wasOpen = filterPanel.classList.contains("open");
    const open = force ?? !wasOpen;
    filterPanel.classList.toggle("open", open);
    scrim.classList.toggle("open", open);
    filterToggle.setAttribute("aria-expanded", String(open));
    if (open) filterPanel.querySelector("button, input, select")?.focus();
    else if (wasOpen) filterToggle.focus();
  }
  const onKey = (e) => { if (e.key === "Escape" && filterPanel.classList.contains("open")) toggleFilters(false); };
  document.addEventListener("keydown", onKey);

  // Nothing synced yet: no search or filters to fiddle with, just the way to get songs in.
  const emptyLib = !ctx.app.state.counts.liked_songs;
  root.append(h("div", { class: ["page", "page-library", emptyLib && "lib-empty"] },
    h("header", { class: "page-head" },
      h("div", {}, h("h1", { class: "display" }, t("library.title")),
        h("p", { class: "lede" }, t("library.lede", { n: ctx.app.state.counts.liked_songs })))),
    h("div", { class: "lib-bar" }, h("div", { class: "search" }, icon("search", 18), search), filterToggle),
    scrim,
    h("div", { class: "lib-grid" }, filterPanel,
      h("section", { class: "lib-main", "aria-label": t("library.results") }, countEl, results, moreBtn))));

  function params() {
    const p = new URLSearchParams();
    if (filters.q) p.set("q", filters.q);
    if (filters.lang.length) p.set("lang", filters.lang.join(","));
    if (filters.src.length) p.set("source", filters.src.join(","));
    Object.entries(filters.moods).forEach(([m, v]) => p.append("mood", `${m}>=${v}`));
    if (filters.any) p.set("any", "1");
    if (filters.energy_min > 1) p.set("energy_min", filters.energy_min);
    if (filters.energy_max < 5) p.set("energy_max", filters.energy_max);
    if (filters.theme) p.set("theme", filters.theme);
    if (filters.status) p.set("status", filters.status);
    p.set("sort", filters.sort);
    return p;
  }

  async function load(more = false) {
    // "Show more" while a filter change is loading would page through the wrong list: ignore it.
    if (more && results.getAttribute("aria-busy") === "true") return;
    if (controller) controller.abort();
    controller = new AbortController();
    const next = more ? offset + PAGE : 0;
    const p = params();
    p.set("offset", next);
    p.set("limit", PAGE);
    results.setAttribute("aria-busy", "true");
    if (!more) results.classList.add("stale");
    try {
      const res = await get(`/api/library?${p}`, { signal: controller.signal });
      offset = next; // only once this page has really arrived
      total = res.total;
      if (!more) replace(results);
      if (!total) {
        replace(results, emptyState());
      } else {
        const list = results.querySelector(".lib-list") || results.appendChild(header());
        res.items.forEach((it) => list.append(row(it)));
      }
      countEl.textContent = t("library.count", { n: total });
      showBtn.textContent = t("library.show_n", { n: total });
      moreBtn.hidden = offset + PAGE >= total;
    } catch (e) {
      if (e.name === "AbortError") return;
      if (more) { ctx.toast(ctx.errorText(e), "error"); return; }
      countEl.textContent = "";
      moreBtn.hidden = true;
      replace(results, h("div", { class: "empty empty-error", role: "alert" }, icon("alert", 28),
        h("p", { class: "empty-title" }, t("library.load_failed")), h("p", { dir: "auto" }, ctx.errorText(e)),
        h("button", { type: "button", class: "btn", on: { click: () => load() } }, t("action.retry"))));
    } finally {
      results.setAttribute("aria-busy", "false");
      results.classList.remove("stale");
    }
  }

  function header() {
    return h("ul", { class: "lib-list" },
      h("li", { class: "lib-row lib-head", "aria-hidden": "true" },
        h("span", {}), h("span", {}, t("library.col_song")), h("span", { class: "col-lang" }, t("library.col_lang")),
        h("span", { class: "col-moods" }, t("library.col_moods")), h("span", { class: "col-energy" }, t("library.col_energy")),
        h("span", { class: "col-dur" }, t("library.col_time"))));
  }

  function row(it) {
    const basis = it.analysed ? t(`basis.${it.basis}`) : t("library.not_analysed");
    return h("li", { class: ["lib-row", !it.analysed && "is-muted"] },
      cover(it, 36),
      h("span", { class: "lib-song" },
        h("a", { href: `#/song/${it.id}`, class: "lib-title", dir: "auto", on: { click: () => { scrollMemo = window.scrollY; } } }, it.title),
        h("span", { class: "lib-artist small", dir: "auto" }, it.artists.join(", ")),
        h("span", { class: "lib-meta small" }, sourceBadges(it.sources), basis, it.edited ? ` · ${t("library.edited")}` : "",
          it.lyrics_status !== "found" && it.lyrics_status !== "instrumental" ? ` · ${t("library.no_lyrics")}` : "")),
      h("span", { class: "col-lang small" }, it.languages.map((l) => l.toUpperCase()).join(" ") || "–"),
      h("span", { class: "col-moods" }, it.analysed ? tapeRow(it.moods, 3) : h("span", { class: "small muted" }, "–")),
      h("span", { class: "col-energy" }, energyPips(it.energy)),
      h("span", { class: "col-dur small num" }, fmtDuration(it.duration_ms)));
  }

  function emptyState() {
    const lib = ctx.app.state.counts.liked_songs;
    if (!lib) {
      return h("div", { class: "empty empty-stage" }, icon("library", 28), h("p", { class: "empty-title" }, t("library.empty_title")),
        h("p", {}, t("library.empty_body")), h("a", { class: "btn btn-primary", href: "#/status" }, t("build.go_status")));
    }
    return h("div", { class: "empty empty-stage" }, icon("search", 28), h("p", { class: "empty-title" }, t("library.none_match")),
      h("p", {}, t("library.none_match_help")), makeReset("btn"));
  }

  await load();
  if (scrollMemo) { window.scrollTo(0, scrollMemo); scrollMemo = 0; }
  return () => { if (controller) controller.abort(); document.removeEventListener("keydown", onKey); };
}
