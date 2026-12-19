// App shell: navigation, routing, theme/language, job polling, toasts, dialogs.
import { api, get, onAuthLost, put } from "./api.js";
import { clear, h, icon, replace } from "./dom.js";
import { getLang, setLang, t } from "./i18n.js";

const NAV = [
  { id: "build", icon: "build" },
  { id: "library", icon: "library" },
  { id: "playlists", icon: "playlists" },
  { id: "status", icon: "status" },
  { id: "settings", icon: "settings" },
];

const VIEWS = {
  build: () => import("./views/build.js"),
  library: () => import("./views/library.js"),
  song: () => import("./views/song.js"),
  playlists: () => import("./views/playlists.js"),
  status: () => import("./views/status.js"),
  settings: () => import("./views/settings.js"),
  welcome: () => import("./views/welcome.js"),
  pair: () => import("./views/pair.js"),
};

const app = {
  state: null,
  jobs: [],
  jobListeners: new Set(),
  cleanup: null,
  session: null,
};
window.__undertone = app; // handy for debugging and the smoke test

// ------------------------------------------------------------------ theme
const darkMq = window.matchMedia("(prefers-color-scheme: dark)");

export function applyTheme(pref) {
  const p = pref || localStorage.getItem("ml-theme") || "system";
  localStorage.setItem("ml-theme", p);
  const mode = p === "system" ? (darkMq.matches ? "dark" : "light") : p;
  document.documentElement.dataset.theme = mode;
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.setAttribute("content", mode === "dark" ? "#131316" : "#e9e8e4");
}
darkMq.addEventListener("change", () => applyTheme());

export function applyLang(lang) {
  setLang(lang || localStorage.getItem("ml-lang") || "en");
  localStorage.setItem("ml-lang", getLang());
}

// ----------------------------------------------------------------- toasts
export function toast(message, kind = "info", { action, timeout = 5200 } = {}) {
  const box = document.getElementById("toasts");
  const el = h("div", { class: ["toast", `toast-${kind}`], role: kind === "error" ? "alert" : "status" },
    h("span", { class: "toast-msg" }, message),
    action ? h("button", { class: "btn btn-ghost btn-sm", type: "button", on: { click: () => { action.run(); el.remove(); } } }, action.label) : null,
    h("button", { class: "icon-btn", type: "button", "aria-label": t("action.dismiss"), on: { click: () => el.remove() } }, icon("close", 16)));
  box.append(el);
  if (timeout) setTimeout(() => el.remove(), timeout);
}

// Server errors carry a stable code. Codes that need no detail are always shown in the UI language;
// for the rest, English keeps the server's specific message and Arabic shows the translated meaning.
const PLAIN_CODES = new Set(["offline", "auth", "csrf", "origin", "internal", "rate_limited", "pair", "owner_only", "busy", "access"]);
export function errorText(e) {
  if (!e) return t("error.generic");
  const known = e.code ? t(`error.code.${e.code}`, {}, null) : null;
  if (known && (PLAIN_CODES.has(e.code) || getLang() !== "en" || !e.message)) return known;
  return e.message || known || t("error.generic");
}

// ---------------------------------------------------------------- dialogs
export function dialog({ title, body, confirmLabel, cancelLabel, danger = false, requireText = null, focus = null }) {
  return new Promise((resolve) => {
    const dlg = document.getElementById("dialog");
    let input = null;
    const confirmBtn = h("button", { class: ["btn", danger ? "btn-danger" : "btn-primary"], type: "submit", value: "ok" },
      confirmLabel || t("action.confirm"));
    if (requireText) {
      input = h("input", { class: "input", type: "text", autocomplete: "off", "aria-label": t("dialog.type_to_confirm", { word: requireText }),
        on: { input: () => { confirmBtn.disabled = input.value.trim() !== requireText; } } });
      confirmBtn.disabled = true;
    }
    const form = h("form", { method: "dialog", class: "dialog-form" },
      h("h2", { class: "dialog-title", id: "dialog-title" }, title),
      body ? (typeof body === "string" ? h("p", { class: "dialog-body" }, body) : body) : null,
      requireText ? h("label", { class: "field" }, h("span", { class: "label" }, t("dialog.type_to_confirm", { word: requireText })), input) : null,
      h("div", { class: "dialog-actions" },
        h("button", { class: "btn btn-ghost", type: "submit", value: "cancel" }, cancelLabel || t("action.cancel")),
        confirmBtn));
    replace(dlg, form);
    dlg.setAttribute("aria-labelledby", "dialog-title");
    const done = () => {
      dlg.removeEventListener("close", done);
      resolve(dlg.returnValue === "ok" ? (input ? input.value : true) : false);
    };
    dlg.addEventListener("close", done);
    dlg.returnValue = "";
    dlg.showModal();
    (focus || input || confirmBtn).focus();
  });
}

// ------------------------------------------------------------------ state
export async function refreshState() {
  app.state = await get("/api/state");
  renderRailFoot();
  return app.state;
}

export async function saveSettings(patch) {
  app.state = await put("/api/settings", patch);
  renderRailFoot();
  return app.state;
}

// ------------------------------------------------------------ job polling
let pollTimer = null;
export function onJobs(fn) {
  app.jobListeners.add(fn);
  fn(app.jobs);
  return () => app.jobListeners.delete(fn);
}

export async function pollJobs(force = false) {
  try {
    const { jobs } = await get("/api/jobs");
    const wasRunning = app.jobs.some((j) => j.status === "running");
    app.jobs = jobs;
    const running = jobs.some((j) => j.status === "running");
    app.jobListeners.forEach((fn) => fn(jobs));
    renderJobBadge(running);
    if (wasRunning && !running) {
      const last = jobs[0];
      if (last) toast(t(`job.finished.${last.status}`, { kind: t(`job.kind.${last.kind}`), msg: last.message || "" }),
        last.status === "failed" ? "error" : "success");
      refreshState().catch(() => {});
    }
    clearTimeout(pollTimer);
    if (running || force) pollTimer = setTimeout(() => pollJobs(), running ? 1200 : 4000);
  } catch {
    clearTimeout(pollTimer);
    pollTimer = setTimeout(() => pollJobs(), 5000);
  }
}

export async function startJob(kind, params = {}) {
  const job = await api("/api/jobs", { method: "POST", body: { kind, ...params } });
  toast(t("job.started", { kind: t(`job.kind.${kind}`) }), "info");
  pollJobs();
  return job;
}

function renderJobBadge(running) {
  document.querySelectorAll('[data-nav="status"] .nav-badge').forEach((b) => { b.hidden = !running; });
}

// ------------------------------------------------------------------- shell
function navItem(item, current, mobile) {
  const active = current === item.id || (current === "song" && item.id === "library");
  return h("a", {
    href: `#/${item.id}`, class: ["nav-item", active && "active"], "data-nav": item.id,
    "aria-current": active ? "page" : null,
  }, icon(item.icon, mobile ? 22 : 20), h("span", { class: "nav-label" }, t(`nav.${item.id}`)),
  h("span", { class: "nav-badge", hidden: true, "aria-label": t("job.running_badge") }));
}

function renderShell(route) {
  const rail = document.getElementById("rail-nav");
  const tabs = document.getElementById("tabbar");
  replace(rail, NAV.map((n) => navItem(n, route, false)));
  replace(tabs, NAV.map((n) => navItem(n, route, true)));
  document.getElementById("brand-sub").textContent = t("brand.tagline");
  document.querySelector(".skip").textContent = t("a11y.skip");
  document.getElementById("app-foot-note").textContent = t("brand.spotify_notice");
  renderJobBadge(app.jobs.some((j) => j.status === "running"));
  renderCredit();
  const hideNav = route === "welcome" || route === "pair" || route === "offline";
  document.documentElement.classList.toggle("no-nav", hideNav);
}

// "Made by Eclipse Mods" + source link: in the rail on desktop, closing every screen on phones.
const SITE = "https://eclipsemods.com";
export const SOURCE_URL = "https://git.eclipsemods.com/eclipse/undertone";
export function credit(cls = "credit") {
  const ext = (href, text) => h("a", { href, target: "_blank", rel: "noopener" }, text);
  return h("p", { class: cls },
    t("brand.made_by_prefix"), ext(SITE, "Eclipse Mods"), t("brand.made_by_suffix"),
    h("span", { class: "credit-sep", "aria-hidden": "true" }, " · "), ext(SOURCE_URL, t("brand.source")));
}

function renderCredit() {
  const foot = document.querySelector(".app-foot");
  const note = document.getElementById("app-foot-note");
  note.textContent = t("brand.spotify_notice");
  foot.querySelector(".credit")?.remove();
  foot.append(credit());
}

// Coverage in the rail. The last numbers seen are kept (two percentages, nothing private) so a reload
// paints them straight away instead of drawing empty bars that then fill.
function renderRailFoot() {
  const foot = document.getElementById("rail-foot");
  if (!foot) return;
  let cov = null;
  if (app.state) {
    const c = app.state.counts;
    const total = c.liked_songs || 0;
    const found = (c.lyrics.found || 0) + (c.lyrics.instrumental || 0);
    const pct = (n) => (total ? Math.round((n / total) * 100) : 0);
    cov = { lyrics: pct(found), analysed: pct(c.analyzed) };
    try { localStorage.setItem("ut-coverage", JSON.stringify(cov)); } catch { /* private mode */ }
  } else {
    try { cov = JSON.parse(localStorage.getItem("ut-coverage")); } catch { cov = null; }
  }
  replace(foot,
    cov ? h("div", { class: "coverage" },
      meter(t("status.lyrics_found"), cov.lyrics),
      meter(t("status.analysed"), cov.analysed)) : h("div", { class: "coverage coverage-pending", "aria-hidden": "true" }),
    h("p", { class: "attribution" }, t("brand.spotify_notice")),
    credit());
}

function meter(label, pct) {
  return h("div", { class: "meter" },
    h("div", { class: "meter-head" }, h("span", {}, label), h("span", { class: "num" }, `${pct}%`)),
    h("div", { class: "meter-track", role: "progressbar", "aria-label": label, "aria-valuenow": pct, "aria-valuemin": 0, "aria-valuemax": 100 },
      h("span", { class: "meter-fill", style: { "--pct": `${pct}%` } })));
}

// A screen that couldn't load says what happened and offers the way out.
function errorState(e, r) {
  const gone = e.status === 404;
  const back = r.name === "song" ? ["#/library", t("error.back_library")] : ["#/build", t("error.back_build")];
  return h("div", { class: "page" },
    h("div", { class: "empty empty-error" },
      icon("alert", 28),
      h("h1", { class: "empty-title" }, gone ? t(r.name === "song" ? "error.song_gone_title" : "error.gone_title") : t("error.load_title")),
      h("p", { dir: gone ? null : "auto" }, gone ? t(r.name === "song" ? "error.song_gone" : "error.gone") : errorText(e)),
      gone
        ? h("a", { class: "btn", href: back[0] }, back[1])
        : h("button", { class: "btn", type: "button", on: { click: () => route() } }, t("action.retry"))));
}

// Couldn't reach the server at start: say so and keep trying, instead of asking to pair.
function offlineState() {
  return h("div", { class: "page" },
    h("div", { class: "empty empty-error", role: "alert" }, icon("alert", 28),
      h("h1", { class: "empty-title" }, t("error.offline_title")),
      h("p", {}, t("error.offline")),
      h("p", { class: "small muted" }, t("error.retrying")),
      h("button", { class: "btn", type: "button", on: { click: () => boot() } }, t("action.retry"))));
}

// ------------------------------------------------------------------ router
function parseRoute() {
  const raw = location.hash.replace(/^#\/?/, "");
  const [pathPart, query = ""] = raw.split("?");
  const parts = pathPart.split("/").filter(Boolean).map(decodeURIComponent);
  return { name: parts[0] || "", parts, query: new URLSearchParams(query) };
}

export function navigate(hash) {
  if (location.hash === hash) route();
  else location.hash = hash;
}

let routeToken = 0;
async function route() {
  // Until boot has the session and state, views can't mount; boot calls route() itself when ready.
  if (!app.booted) return;
  let r = parseRoute();
  const s = app.state;
  if (!app.session) {
    renderShell("offline");
    const main = document.getElementById("main");
    replace(main, offlineState());
    main.removeAttribute("aria-busy");
    return;
  }
  if (r.name === "pair") { /* always allowed */ }
  else if (!app.session?.authenticated) { r = { name: "pair", parts: ["pair"], query: new URLSearchParams() }; }
  else if (!r.name) { r.name = s && !s.settings.onboarded ? "welcome" : "build"; }
  if (!VIEWS[r.name]) r.name = "build";
  const token = ++routeToken;
  renderShell(r.name);
  const main = document.getElementById("main");
  if (app.cleanup) { try { app.cleanup(); } catch { /* ignore */ } app.cleanup = null; }
  main.setAttribute("aria-busy", "true");
  main.dataset.loading = t("action.loading");
  let mod;
  try {
    mod = await VIEWS[r.name]();
  } catch (e) {
    replace(main, errorState(e && e.status ? e : { code: "offline" }, r));
    main.removeAttribute("aria-busy");
    return;
  }
  if (token !== routeToken) return;
  clear(main);
  const ctx = { app, params: r.parts.slice(1), query: r.query, toast, navigate, dialog, refreshState, saveSettings, startJob, onJobs, errorText };
  try {
    app.cleanup = (await mod.mount(main, ctx)) || null;
  } catch (e) {
    if (app.unloading) return;
    if (e.status !== 404) console.error(e);
    replace(main, errorState(e, r));
  }
  main.removeAttribute("aria-busy");
  try { // what the next reload's first paint (boot.js, predictRoute) should expect
    localStorage.setItem("ut-authed", app.session.authenticated ? "1" : "0");
    if (s) localStorage.setItem("ut-onboarded", s.settings.onboarded ? "1" : "0");
  } catch { /* private mode */ }
  const title = t(`nav.${r.name}`, {}, null) || "Undertone";
  document.title = r.name === "build" ? "Undertone" : `${title} · Undertone`;
  if (document.activeElement === document.body || !main.contains(document.activeElement)) {
    const heading = main.querySelector("h1");
    if (heading) { heading.setAttribute("tabindex", "-1"); heading.focus({ preventScroll: true }); }
  }
}

window.addEventListener("hashchange", route);
window.addEventListener("beforeunload", () => { app.unloading = true; });
window.addEventListener("ml:lang", () => route());

// -------------------------------------------------------------------- boot
// The screen boot will most likely land on, from the hash and what the last visit learned.
function predictRoute() {
  const name = parseRoute().name;
  let authed = null, onboarded = null;
  try { authed = localStorage.getItem("ut-authed"); onboarded = localStorage.getItem("ut-onboarded"); } catch { /* private mode */ }
  if (name === "pair" || authed === "0") return "pair";
  if (!name) return onboarded === "0" ? "welcome" : "build";
  return VIEWS[name] ? name : "build";
}

let bootRetry = null;
let listening = false;
async function boot() {
  clearTimeout(bootRetry);
  applyTheme();
  applyLang();
  if (!listening) {
    listening = true;
    onAuthLost(() => { app.session = { authenticated: false }; navigate("#/pair"); });
    window.addEventListener("online", () => { document.body.classList.remove("offline"); if (!app.session) boot(); });
    window.addEventListener("offline", () => { document.body.classList.add("offline"); toast(t("error.offline"), "error"); });
    registerWorker();
  }
  // Paint the frame straight away (navigation, labels, last coverage) for the screen we expect;
  // the view itself waits for the session and state, and its code downloads meanwhile.
  if (!app.booted) {
    const guess = predictRoute();
    renderShell(guess);
    renderRailFoot();
    VIEWS[guess]?.().catch(() => {});
  }
  // When the last visit was signed in, ask for the state alongside the session (one round trip, not two).
  let early = null;
  try { if (localStorage.getItem("ut-authed") === "1") early = get("/api/state").catch(() => null); } catch { /* private mode */ }
  try {
    app.session = await get("/api/session");
    if (app.session.authenticated) {
      const st = early && await early;
      if (st) { app.state = st; renderRailFoot(); } else await refreshState();
      const ui = app.state.settings.ui;
      if (!localStorage.getItem("ml-lang-set")) applyLang(ui.lang);
      if (!localStorage.getItem("ml-theme-set")) applyTheme(ui.theme);
      pollJobs();
    }
    document.body.classList.remove("offline");
  } catch (e) {
    if (e.code === "offline" || !e.status || e.status >= 500) {
      // Network or server trouble is not the same as "not paired": show it, retry by itself.
      app.session = null;
      document.body.classList.add("offline");
      bootRetry = setTimeout(boot, 4000);
    } else {
      app.session = { authenticated: false };
      toast(errorText(e), "error");
    }
  }
  app.booted = true;
  await route();
  document.body.classList.add("ready");
}

// A new version installs in the background; offer the reload instead of switching under the user.
function registerWorker() {
  if (!("serviceWorker" in navigator) || !window.isSecureContext) return;
  const offer = (worker) => toast(t("app.update_ready"), "info", { timeout: 0,
    action: { label: t("app.reload"), run: () => worker.postMessage("skip-waiting") } });
  navigator.serviceWorker.register("/sw.js").then((reg) => {
    if (reg.waiting && navigator.serviceWorker.controller) offer(reg.waiting);
    reg.addEventListener("updatefound", () => {
      const w = reg.installing;
      if (!w) return;
      w.addEventListener("statechange", () => { if (w.state === "installed" && navigator.serviceWorker.controller) offer(w); });
    });
  }).catch(() => {});
  const hadController = !!navigator.serviceWorker.controller;
  let reloading = false;
  navigator.serviceWorker.addEventListener("controllerchange", () => {
    if (hadController && !reloading) { reloading = true; location.reload(); }
  });
}

export { app };
boot();
