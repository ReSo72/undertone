// Settings additions kept out of settings.js: song list file import,
// local folder check, local AI setup detection, and the phone pairing steps.
import { get, post, put } from "../api.js";
import { h, icon, replace } from "../dom.js";
import { fmtNum, t } from "../i18n.js";
import { platformName } from "../sources.js";

async function copy(ctx, text) {
  try { await navigator.clipboard.writeText(text); ctx.toast(t("welcome.copied"), "success"); }
  catch { ctx.toast(t("welcome.copy_failed"), "error"); }
}

export function copyCmd(ctx, cmd) {
  return h("div", { class: "copy-row" }, h("code", { class: "code-inline", dir: "ltr", translate: "no" }, cmd),
    h("button", { type: "button", class: "btn btn-ghost btn-sm", "aria-label": t("setup.copy_cmd", { cmd }), on: { click: () => copy(ctx, cmd) } },
      icon("copy", 16), h("span", {}, t("action.copy"))));
}

// ----------------------------------------------------- source form rows
// Called from settings.js sourceForm(); `txt(key, opts)` and `add(key, el)` register inputs that Save sends.
export function extraSourceRows(src, { txt, add, field, fid, st, ctx, onSources }) {
  const rows = [];
  if (src.file_import) rows.push(fileImport(src, ctx, onSources));
  return rows;
}

function fileImport(src, ctx, onSources) {
  const id = `imp-${src.id}`;
  const status = h("p", { class: "small", role: "status" });
  const input = h("input", { type: "file", id, accept: ".csv,.tsv,.txt,text/csv,text/plain", class: "file-input" });
  const go = h("button", { type: "button", class: "btn btn-secondary btn-sm", on: { click: async (e) => {
    const f = input.files && input.files[0];
    if (!f) { status.textContent = t("import.pick_first"); input.focus(); return; }
    if (f.size > 4 * 1024 * 1024) { status.textContent = t("import.too_big"); return; }
    const b = e.currentTarget; b.disabled = true;
    try {
      const text = await f.text();
      const r = await post(`/api/sources/${src.id}/import`, { text });
      status.textContent = t("import.done", { n: fmtNum(r.imported), new: fmtNum(r.new) });
      ctx.toast(t("import.done", { n: fmtNum(r.imported), new: fmtNum(r.new) }), "success");
      await onSources(r.sources);
    } catch (err) { status.textContent = ctx.errorText(err); }
    finally { b.disabled = false; }
  } } }, icon("up", 16), h("span", {}, t("import.button")));
  return h("div", { class: "field import-box" },
    h("span", { class: "label" }, t("import.title")),
    h("ol", { class: "how small" },
      h("li", {}, t(`import.step1.${src.id}`, { platform: platformName(src.id) }, t("import.step1", { platform: platformName(src.id) }))),
      h("li", {}, t("import.step2")),
      h("li", {}, t("import.step3"))),
    h("div", { class: "row gap wrap" }, input, go),
    h("span", { class: "small muted" }, t("import.formats")), status);
}

// ----------------------------------------------------- local folder
export function localFolderRows(src, { txt, field, fid, ctx }) {
  const input = txt("folder", { placeholder: navigator.platform && /Win/i.test(navigator.platform) ? "C:\\Users\\you\\Music" : "/home/you/Music" });
  const result = h("div", { class: "folder-check", role: "status", "aria-live": "polite" });
  const suggest = h("div", { class: "row gap wrap" });
  get("/api/local/suggest").then((r) => {
    replace(suggest, (r.suggestions || []).filter((p) => p !== input.value).map((p) => h("button", { type: "button", class: "btn btn-ghost btn-sm",
      on: { click: () => { input.value = p; check(); } } }, icon("plus", 14), h("span", { dir: "ltr" }, t("local.use", { path: p })))));
  }).catch(() => {});
  async function check() {
    const v = input.value.trim();
    if (!v) { replace(result, h("p", { class: "small notice-inline" }, t("local.err.empty"))); return; }
    replace(result, h("p", { class: "small muted" }, t("local.checking")));
    try {
      const r = await post("/api/local/check", { folder: v });
      const types = Object.entries(r.by_type || {}).map(([k, n]) => `${k.slice(1)} ${fmtNum(n)}`).join(" · ");
      replace(result,
        !r.readable ? h("p", { class: "small notice-inline" }, t("local.err.denied")) :
          r.supported ? h("p", { class: "small ok-text" }, icon("check", 14), " ", t(r.truncated ? "local.found_many" : "local.found", { n: fmtNum(r.supported) }), types ? ` (${types})` : "")
            : h("p", { class: "small notice-inline" }, t("local.none")),
        r.lrc ? h("p", { class: "small muted" }, t("local.lrc", { n: fmtNum(r.lrc) })) : null,
        r.unsupported ? h("p", { class: "small muted" }, t("local.unsupported", { n: fmtNum(r.unsupported), types: r.unsupported_types.join(", ") })) : null,
        r.folders_denied ? h("p", { class: "small notice-inline" }, t("local.some_denied", { n: fmtNum(r.folders_denied) })) : null,
        !r.tags ? h("p", { class: "small muted" }, t("local.no_tags"), " ", h("code", { dir: "ltr" }, "pip install \"undertone[local]\"")) : null);
    } catch (e) {
      replace(result, h("p", { class: "small notice-inline" }, t(`local.err.${e.code}`, {}, ctx.errorText(e))));
    }
  }
  return [
    field(`${fid}-folder`, t("sources.folder"), input, src.tags ? t("sources.tags_on") : t("sources.tags_off")),
    h("p", { class: "small muted" }, t("local.path_help")),
    suggest,
    h("div", { class: "row gap wrap" }, h("button", { type: "button", class: "btn btn-ghost btn-sm", on: { click: check } }, icon("search", 16), h("span", {}, t("local.check")))),
    result,
  ];
}

// ----------------------------------------------------- local AI setup
const STATE_PILL = { detected: "pill-ok", not_running: "", not_installed: "", hosted: "" };

export function localSetup(ctx, { onUse } = {}) {
  const s = ctx.app.state;
  const box = h("div", { class: "local-setup" });
  if (!s.local) return null;
  if (s.hosted) {
    return h("div", { class: "local-setup notice small" }, icon("alert", 16), h("p", {}, t("setup.hosted")));
  }
  const cards = {};
  for (const pid of ["claude_code", "ollama", "lmstudio"]) {
    cards[pid] = h("div", { class: "setup-card", "aria-live": "polite" },
      h("div", { class: "setup-head" }, h("span", { class: "setup-name" }, t(`provider.name.${pid}`)), h("span", { class: "pill" }, t("setup.checking"))));
    box.append(cards[pid]);
  }

  function fixBlock(pid, r) {
    const out = [];
    const fix = r.fix;
    if (!fix) return out;
    out.push(h("p", { class: "small" }, t(`setup.fix.${fix}`, { model: r.suggested_model || "" })));
    const cmd = {
      install_claude: "npm install -g @anthropic-ai/claude-code", sign_in_claude: "claude", reinstall_claude: "npm install -g @anthropic-ai/claude-code",
      start_ollama: "ollama serve", pull_model: `ollama pull ${r.suggested_model || "qwen3:8b"}`,
      install_ollama: null, install_lmstudio: null, start_lmstudio: "lms server start", download_model: `lms get ${r.suggested_model || "qwen3-8b"}`,
      load_model: `lms load ${(r.models || [])[0] || r.suggested_model || "qwen3-8b"}`,
    }[fix];
    if (cmd) out.push(copyCmd(ctx, cmd));
    if (fix === "install_claude") out.push(copyCmd(ctx, "claude"));
    const link = { install_ollama: "https://ollama.com/download", install_lmstudio: "https://lmstudio.ai/download", install_claude: "https://docs.anthropic.com/en/docs/claude-code" }[fix];
    if (link) out.push(h("a", { class: "small", href: link, target: "_blank", rel: "noopener noreferrer" }, t("setup.download"), " ", icon("external", 12)));
    return out;
  }

  function render(pid, r) {
    const card = cards[pid];
    const details = [];
    if (r.version) details.push(r.version);
    if (pid === "claude_code" && r.signed_in) details.push(t("setup.signed_in"));
    if (r.models && r.models.length) details.push(t("setup.models", { n: r.models.length }));
    if (r.loaded && r.loaded.length) details.push(t("setup.loaded", { list: r.loaded.join(", ") }));
    const test = h("button", { type: "button", class: "btn btn-ghost btn-sm", on: { click: (e) => run(pid, e.currentTarget) } }, icon("refresh", 16), h("span", {}, t("setup.test")));
    const models = (r.loaded && r.loaded.length ? r.loaded : r.models || []).slice(0, 6);
    replace(card,
      h("div", { class: "setup-head" },
        h("span", { class: "setup-name" }, t(`provider.name.${pid}`)),
        h("span", { class: ["pill", STATE_PILL[r.state]] }, t(`setup.state.${r.state}`)),
        test),
      details.length ? h("p", { class: "small muted", dir: "auto" }, details.join(" · ")) : null,
      fixBlock(pid, r),
      onUse && r.state === "detected" && models.length && pid !== "claude_code" ? h("div", { class: "row gap wrap" },
        models.map((m) => h("button", { type: "button", class: "btn btn-ghost btn-sm", on: { click: () => onUse(pid, m) } }, t("setup.use_model", { model: m })))) : null,
      onUse && r.state === "detected" && pid === "claude_code" ? h("div", { class: "row gap wrap" },
        h("button", { type: "button", class: "btn btn-ghost btn-sm", on: { click: () => onUse(pid, "") } }, t("setup.use_claude"))) : null);
  }

  async function run(only, btn) {
    if (btn) btn.disabled = true;
    try {
      const r = await get(`/api/providers-detect${only ? `?only=${only}` : ""}`);
      for (const [pid, res] of Object.entries(r.results)) render(pid, res);
    } catch (e) {
      for (const pid of only ? [only] : Object.keys(cards)) replace(cards[pid], h("p", { class: "small" }, ctx.errorText(e)));
    } finally { if (btn) btn.disabled = false; }
  }
  run();
  return h("div", { class: "local-setup-wrap" }, h("h3", { class: "label" }, t("setup.title")), h("p", { class: "small muted" }, t("setup.help")), box);
}

// ----------------------------------------------------- phone pairing steps
export function pairSteps(lan, ctx) {
  return h("ol", { class: "how pair-steps" },
    h("li", {}, t("pair.step1")),
    h("li", {}, t("pair.step2"), copyCmd(ctx, lan.url)),
    h("li", {}, t("pair.step3")),
    h("li", {}, t("pair.step4")));
}

export async function useLocalModel(ctx, pid, model) {
  const body = { activate: true };
  if (model) body.model = model;
  await put(`/api/providers/${pid}`, body);
  await ctx.refreshState();
  ctx.toast(t("setup.now_using", { name: t(`provider.name.${pid}`), model: model || "" }), "success");
}
