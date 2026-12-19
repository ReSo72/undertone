// Settings: appearance, AI providers, analysis, phone pairing, Spotify, data & privacy.
import { del, get, post, put } from "../api.js";
import { h, icon, replace, uid } from "../dom.js";
import { fmtDate, t } from "../i18n.js";
import { SOURCE_URL, applyLang, applyTheme } from "../app.js";
import { platformName } from "../sources.js";
import { extraSourceRows, localFolderRows, localSetup, pairSteps, useLocalModel } from "./settings-extra.js";

export async function mount(root, ctx) {
  const page = h("div", { class: "page page-settings" });
  root.append(page);
  let providers = (await get("/api/providers")).providers;
  let musicSources = (await get("/api/sources").catch(() => ({ sources: [] }))).sources;
  let lan = ctx.app.state.local ? await get("/api/lan").catch(() => null) : null;
  render();
  const target = ctx.query.get("s");
  if (target) requestAnimationFrame(() => document.getElementById(`s-${target}`)?.scrollIntoView({ block: "start" }));

  function section(id, title, ...body) {
    return h("section", { class: "panel settings-section", id: `s-${id}`, "aria-labelledby": `${id}-h` },
      h("h2", { class: "h3", id: `${id}-h` }, title), ...body);
  }

  // A switch that saves on change. Owner-only switches are disabled on paired phones.
  function toggle(id, label, help, checked, patch, { disabled = false } = {}) {
    const input = h("input", { type: "checkbox", id, class: "switch-input", checked, disabled,
      on: { change: async () => {
        try { await ctx.saveSettings(patch(input.checked)); ctx.toast(t("settings.saved"), "success"); }
        catch (e) { input.checked = !input.checked; ctx.toast(ctx.errorText(e), "error"); }
      } } });
    return h("div", { class: "field" },
      h("label", { class: "switch", for: id }, input, h("span", { class: "switch-ui", "aria-hidden": "true" }), h("span", {}, label)),
      help ? h("span", { class: "small muted" }, help) : null);
  }

  function render() {
    const s = ctx.app.state;
    replace(page,
      h("header", { class: "page-head" }, h("h1", { class: "display" }, t("settings.title"))),
      h("nav", { class: "settings-toc", "aria-label": t("settings.sections") },
        ["appearance", "sources", "ai", "analysis", "phone", "sessions", "spotify", "privacy", "about"].map((k) => h("a", { href: `#/settings`, "data-target": `s-${k}`,
          on: { click: (e) => { e.preventDefault(); document.getElementById(`s-${k}`)?.scrollIntoView({ behavior: "smooth", block: "start" }); } } }, t(`settings.${k}`)))),
      appearance(s), sourcesSection(s), ai(s), analysisSection(s), phone(s), devices(s), spotifySection(s), privacy(s), about(s));
  }

  // ------------------------------------------------------------ appearance
  function appearance(s) {
    const lang = localStorage.getItem("ml-lang") || s.settings.ui.lang;
    const theme = localStorage.getItem("ml-theme") || s.settings.ui.theme;
    const radios = (name, value, opts, onChange) => h("div", { class: "seg", role: "radiogroup", "aria-label": t(`settings.${name}`) },
      opts.map(([v, label, ic]) => {
        const id = `${name}-${v}`;
        return h("span", { class: "seg-opt" },
          h("input", { type: "radio", name, id, value: v, checked: v === value, on: { change: () => onChange(v) } }),
          h("label", { for: id }, ic ? icon(ic, 16) : null, h("span", {}, label)));
      }));
    return section("appearance", t("settings.appearance"),
      h("div", { class: "field" }, h("span", { class: "label" }, t("settings.lang")),
        radios("lang", lang, [["en", "English"], ["ar", "العربية"]], async (v) => {
          localStorage.setItem("ml-lang-set", "1");
          applyLang(v);
          ctx.saveSettings({ ui: { lang: v } }).catch(() => {});
        })),
      h("div", { class: "field" }, h("span", { class: "label" }, t("settings.theme")),
        radios("theme", theme, [["system", t("settings.theme_system")], ["dark", t("settings.theme_dark"), "moon"], ["light", t("settings.theme_light"), "sun"]], (v) => {
          localStorage.setItem("ml-theme-set", "1");
          applyTheme(v);
          ctx.saveSettings({ ui: { theme: v } }).catch(() => {});
        })));
  }

  // ---------------------------------------------------------- music sources
  function sourcesSection(s) {
    const owner = s.local;
    const list = h("div", { class: "source-list" }, musicSources.map((src) => sourceCard(src, owner)));
    return section("sources", t("settings.sources"),
      h("p", { class: "small muted" }, t("sources.help")), list,
      owner ? null : h("p", { class: "small muted" }, t("sources.owner_only")));
  }

  function capChips(src) {
    return h("span", { class: "tape-row" }, ["library", "create", "cover", "search", "export"].filter((k) => src[k])
      .map((k) => h("span", { class: "pill" }, t(`sources.cap.${k}`))));
  }

  function sourceCard(src, owner) {
    const unsupported = src.auth === "unsupported";
    const flagOff = src.feature_flag && !(src.settings || {}).enabled;
    const stateText = unsupported ? t("sources.unsupported") : src.connected ? t("sources.connected")
      : flagOff ? t("sources.flag_off") : src.configured ? t("sources.ready") : t("sources.not_set_up");
    const open = !unsupported && owner && (src.connected || src.configured) && !src.connected;
    return h("details", { class: ["source-card", src.connected && "connected"], open: open || null },
      h("summary", { class: "source-head" },
        h("span", { class: "source-name" }, platformName(src.id)),
        h("span", { class: ["pill", src.connected && "pill-ok"] }, stateText),
        src.songs ? h("span", { class: "small muted num" }, t("sources.songs", { n: src.songs })) : null),
      h("div", { class: "source-body" },
        unsupported ? h("p", { class: "small" }, t(`sources.why.${src.id}`, {}, src.unsupported_reason)) : [
          capChips(src),
          h("p", { class: "small muted" }, t(`sources.note.${src.id}`, {}, src.note)),
          owner ? sourceForm(src) : null]));
  }

  function field(id, label, input, help) {
    return h("label", { class: "field", for: id }, h("span", { class: "label" }, label), input,
      help ? h("span", { class: "small muted" }, help) : null);
  }

  function sourceForm(src) {
    const fid = `src-${src.id}`;
    const st = src.settings || {};
    const inputs = {};
    const add = (key, el) => { inputs[key] = el; return el; };
    // IDs, keys and paths are always left-to-right, also in the Arabic UI
    const txt = (key, opts = {}) => add(key, h("input", { class: "input", type: opts.secret ? "password" : "text", id: `${fid}-${key}`,
      value: opts.secret ? "" : (st[key] ?? ""), autocomplete: "off", spellcheck: "false", placeholder: opts.placeholder || "", dir: "ltr" }));
    const rows = [];
    if (src.id === "spotify") {
      rows.push(h("p", { class: "small" }, h("a", { href: "#/settings?s=spotify", class: "link-arrow", on: { click: (e) => {
        e.preventDefault(); document.getElementById("s-spotify")?.scrollIntoView({ behavior: "smooth" }); } } }, t("sources.spotify_below"), icon("chevron", 14))));
    }
    if (src.redirect_uri) {
      rows.push(h("div", { class: "field" }, h("span", { class: "label" }, t("sources.redirect")),
        h("div", { class: "copy-row" }, h("code", { class: "code-inline", dir: "ltr" }, src.redirect_uri),
          h("button", { type: "button", class: "btn btn-ghost btn-sm", on: { click: async () => {
            try { await navigator.clipboard.writeText(src.redirect_uri); ctx.toast(t("welcome.copied"), "success"); }
            catch { ctx.toast(t("welcome.copy_failed"), "error"); } } } }, icon("copy", 16), h("span", {}, t("action.copy")))),
        h("span", { class: "small muted" }, t(`sources.redirect_help.${src.id}`, {}, ""))));
    }
    if (src.id === "youtube" || src.id === "tidal") {
      rows.push(field(`${fid}-client_id`, t("sources.client_id"), txt("client_id")));
      rows.push(field(`${fid}-client_secret`, t("sources.client_secret"), txt("client_secret", { secret: true, placeholder: t("sources.secret_placeholder") }),
        t(`sources.secret_help.${src.id}`)));
    }
    if (src.id === "youtube") {
      const mo = add("music_only", h("input", { type: "checkbox", id: `${fid}-music_only`, checked: st.music_only !== false }));
      rows.push(h("label", { class: "check", for: `${fid}-music_only` }, mo, h("span", {}, t("sources.music_only"))));
      if (src.quota) rows.push(h("p", { class: "small muted" }, t("sources.quota", { used: src.quota.units_used, total: src.quota.units_daily,
        s_used: src.quota.searches_used, s_total: src.quota.searches_daily })));
    }
    if (src.id === "tidal") rows.push(field(`${fid}-country`, t("sources.country"), txt("country", { placeholder: "US" })));
    if (src.id === "lastfm") {
      rows.push(field(`${fid}-username`, t("sources.username"), txt("username")));
      rows.push(field(`${fid}-api_key`, t("sources.api_key"), txt("api_key", { secret: true, placeholder: t("sources.secret_placeholder") })));
    }
    if (src.id === "local") rows.push(...localFolderRows(src, { txt, field, fid, ctx }));
    rows.push(...extraSourceRows(src, { txt, add, field, fid, st, ctx,
      onSources: async (list) => { musicSources = list; await ctx.refreshState(); render(); } }));
    if (src.id === "apple") {
      const en = add("enabled", h("input", { type: "checkbox", id: `${fid}-enabled`, checked: !!st.enabled }));
      rows.push(h("p", { class: "notice small" }, icon("alert", 16), h("span", {}, t("sources.apple_membership"))));
      rows.push(h("label", { class: "check", for: `${fid}-enabled` }, en, h("span", {}, t("sources.apple_enable"))));
      rows.push(field(`${fid}-team_id`, t("sources.team_id"), txt("team_id")));
      rows.push(field(`${fid}-key_id`, t("sources.key_id"), txt("key_id")));
      rows.push(field(`${fid}-private_key`, t("sources.p8"), add("private_key", h("textarea", { class: "input", rows: 4, id: `${fid}-private_key`,
        spellcheck: "false", placeholder: "-----BEGIN PRIVATE KEY-----", dir: "ltr" }))));
      rows.push(field(`${fid}-music_user_token`, t("sources.user_token"), txt("music_user_token", { secret: true, placeholder: t("sources.secret_placeholder") }),
        t("sources.user_token_help")));
    }
    const status = h("p", { class: "small", role: "status" });
    async function save() {
      const body = {};
      for (const [k, el] of Object.entries(inputs)) {
        if (el.type === "checkbox") body[k] = el.checked;
        else if (el.value !== "" || (!["client_secret", "api_key", "private_key", "music_user_token"].includes(k) && k in st)) body[k] = el.value;
      }
      const r = await put(`/api/sources/${src.id}`, body);
      musicSources = r.sources;
      await ctx.refreshState();
    }
    const busy = async (btn, fn) => { btn.disabled = true; try { await fn(); } catch (e) { status.textContent = ctx.errorText(e); } finally { btn.disabled = false; } };
    const actions = h("div", { class: "row gap wrap" });
    if (src.id !== "spotify") {
      actions.append(h("button", { type: "button", class: "btn btn-secondary", on: { click: (e) => busy(e.currentTarget, async () => {
        await save(); status.textContent = t("settings.saved"); render(); document.querySelector(`#s-sources details.source-card`)?.scrollIntoView({ block: "nearest" });
      }) } }, t("action.save")));
    }
    if (src.auth === "oauth" && src.id !== "spotify" || src.id === "apple") {
      actions.append(h("button", { type: "button", class: "btn btn-ghost", on: { click: (e) => busy(e.currentTarget, async () => {
        await save();
        const r = await post(`/api/sources/${src.id}/connect`);
        if (r.popup) { appleConnect(r.url, status); return; }
        if (r.url) { window.open(r.url, "_blank", "noopener"); status.textContent = t("sources.finish_in_tab"); pollConnected(src.id); }
      }) } }, src.connected ? t("sources.reconnect") : t("sources.connect")));
    }
    if (src.id === "youtube" && src.connected && !src.can_create) {
      actions.append(h("button", { type: "button", class: "btn btn-ghost", on: { click: (e) => busy(e.currentTarget, async () => {
        const r = await post(`/api/sources/youtube/connect`, { write: true });
        window.open(r.url, "_blank", "noopener"); status.textContent = t("sources.finish_in_tab"); pollConnected("youtube");
      }) } }, t("sources.allow_create")));
    }
    if (src.connected && src.library) {
      actions.append(h("button", { type: "button", class: "btn btn-ghost", on: { click: (e) => busy(e.currentTarget, async () => {
        await ctx.startJob("sync", { source: src.id });
      }) } }, src.id === "local" ? (src.songs ? t("local.rescan") : t("sources.scan")) : t("sources.sync")));
    }
    if (src.connected && src.id !== "spotify") {
      actions.append(h("button", { type: "button", class: "btn btn-ghost", on: { click: (e) => busy(e.currentTarget, async () => {
        const box = h("input", { type: "checkbox", id: `${fid}-del` });
        const forget = h("input", { type: "checkbox", id: `${fid}-forget` });
        const ok = await ctx.dialog({ title: t("sources.disconnect_title", { platform: platformName(src.id) }),
          body: h("div", {}, h("p", {}, t("sources.disconnect_body")),
            h("label", { class: "check", for: `${fid}-del` }, box, h("span", {}, t("sources.also_delete"))),
            src.id !== "local" ? h("label", { class: "check", for: `${fid}-forget` }, forget, h("span", {}, t("sources.forget_credentials"))) : null),
          confirmLabel: t("sources.disconnect"), danger: true });
        if (!ok) return;
        await post(`/api/sources/${src.id}/disconnect`, { delete_data: box.checked, forget_credentials: forget.checked });
        musicSources = (await get("/api/sources")).sources;
        await ctx.refreshState();
        render();
      }) } }, t("sources.disconnect")));
    }
    return h("div", { class: "source-form" }, rows, actions, status);
  }

  // Apple Music: a sandboxed popup runs MusicKit and posts the Music User Token back to this page.
  function appleConnect(url, status) {
    const nonce = Array.from(crypto.getRandomValues(new Uint8Array(18)), (b) => b.toString(16).padStart(2, "0")).join("");
    const win = window.open(`${url}?nonce=${nonce}`, "ut-apple", "popup,width=520,height=760");
    if (!win) { status.textContent = t("sources.popup_blocked"); return; }
    status.textContent = t("sources.finish_in_tab");
    const onMessage = async (e) => {
      if (e.source !== win || !e.data || e.data.type !== "undertone-apple-token" || e.data.nonce !== nonce) return;
      window.removeEventListener("message", onMessage);
      try {
        const r = await put("/api/sources/apple", { music_user_token: String(e.data.token || "") });
        musicSources = r.sources;
        await ctx.refreshState();
        render();
        ctx.toast(t("sources.now_connected", { platform: platformName("apple") }), "success");
      } catch (err) { ctx.toast(ctx.errorText(err), "error"); }
    };
    window.addEventListener("message", onMessage);
    setTimeout(() => window.removeEventListener("message", onMessage), 10 * 60 * 1000);
  }

  function pollConnected(sid) {
    const until = Date.now() + 5 * 60 * 1000;
    const timer = setInterval(async () => {
      const data = await get("/api/sources").catch(() => null);
      const src = data && data.sources.find((x) => x.id === sid);
      if ((src && src.connected) || Date.now() > until) {
        clearInterval(timer);
        if (data) musicSources = data.sources;
        await ctx.refreshState().catch(() => {});
        render();
        if (src && src.connected) ctx.toast(t("sources.now_connected", { platform: platformName(sid) }), "success");
      }
    }, 2500);
  }

  // -------------------------------------------------------------------- AI
  function ai(s) {
    const active = s.settings.provider;
    const list = h("div", { class: "provider-list", role: "radiogroup", "aria-label": t("settings.provider") });
    providers.forEach((p) => {
      const id = `prov-${p.id}`;
      const selected = p.id === active;
      const tag = p.local ? t("provider.local") : p.kind === "claude_code" ? t("provider.no_key") : p.has_key ? t("provider.key_saved") : t("provider.needs_key");
      list.append(h("div", { class: ["provider", selected && "selected"] },
        h("div", { class: "provider-head" },
          h("input", { type: "radio", name: "provider", id, value: p.id, checked: selected,
            on: { change: async () => { try { await put(`/api/providers/${p.id}`, { activate: true }); await ctx.refreshState(); providers = (await get("/api/providers")).providers; render(); document.getElementById(id)?.focus(); } catch (e) { ctx.toast(ctx.errorText(e), "error"); } } } }),
          h("label", { for: id, class: "provider-name" }, p.label),
          h("span", { class: ["pill", p.has_key || p.local || p.kind === "claude_code" ? "pill-ok" : ""] }, tag)),
        selected ? providerForm(p) : null));
    });
    const setup = localSetup(ctx, { onUse: async (pid, model) => {
      try { await useLocalModel(ctx, pid, model); providers = (await get("/api/providers")).providers; render(); }
      catch (e) { ctx.toast(ctx.errorText(e), "error"); }
    } });
    return section("ai", t("settings.ai"), h("p", { class: "small muted" }, t("settings.ai_help")), setup, list,
      h("p", { class: "small muted" }, t("settings.keystore", { where: t(`keystore.${s.keystore}`) })));
  }

  function providerForm(p) {
    if (p.kind === "claude_code") {
      return h("div", { class: "provider-form" }, h("p", { class: "small" }, t("provider.claude_code_help")),
        h("pre", { class: "code" }, "undertone export-pending\n# then in Claude Code:  /playlist <your request>\nundertone import-analysis data/batches"));
    }
    const fid = uid("pf");
    const model = h("input", { class: "input", type: "text", id: `${fid}-model`, value: p.model || "", list: `${fid}-models`, autocomplete: "off", spellcheck: "false",
      placeholder: p.default_model || t("provider.model_placeholder") });
    const models = h("datalist", { id: `${fid}-models` }, (p.suggested_models || []).map((m) => h("option", { value: m })));
    const base = h("input", { class: "input", type: "url", id: `${fid}-base`, value: p.base_url || "", spellcheck: "false" });
    const key = h("input", { class: "input", type: "password", id: `${fid}-key`, autocomplete: "off", spellcheck: "false",
      placeholder: p.has_key ? t("provider.key_saved_placeholder") : t("provider.key_placeholder") });
    const pin = h("input", { class: "input input-num", type: "number", step: "0.01", min: 0, id: `${fid}-pin`, value: p.price_in ?? "" });
    const pout = h("input", { class: "input input-num", type: "number", step: "0.01", min: 0, id: `${fid}-pout`, value: p.price_out ?? "" });
    const result = h("p", { class: "small", role: "status" });
    const showBase = p.local || p.id === "custom" || p.kind === "openai";
    const loadModels = h("button", { type: "button", class: "btn btn-ghost btn-sm", on: { click: async (e) => {
      const b = e.currentTarget; b.disabled = true;
      try {
        const r = await get(`/api/providers/${p.id}/models`);
        replace(models, r.models.map((m) => h("option", { value: m })));
        result.textContent = r.error ? r.error : t("provider.models_loaded", { n: r.models.length });
      } catch (err) { result.textContent = ctx.errorText(err); }
      b.disabled = false;
    } } }, t("provider.load_models"));

    async function save(test) {
      const body = { model: model.value.trim(), price_in: pin.value, price_out: pout.value };
      if (showBase) body.base_url = base.value.trim();
      if (key.value) body.api_key = key.value;
      try {
        providers = (await put(`/api/providers/${p.id}`, body)).providers;
        key.value = "";
        await ctx.refreshState();
        result.textContent = t("provider.saved");
        if (test) {
          result.textContent = t("provider.testing");
          const r = await post(`/api/providers/${p.id}/test`);
          result.textContent = r.ok ? t("provider.test_ok", { model: r.model, ms: r.ms }) : t("provider.test_odd");
        }
        const keep = document.activeElement?.id;
        render();
        if (keep) document.getElementById(keep)?.focus();
        const again = document.querySelector(".provider.selected [role=status]");
        if (again) again.textContent = result.textContent;
      } catch (err) { result.textContent = ctx.errorText(err); }
    }

    return h("div", { class: "provider-form" },
      h("label", { class: "field", for: `${fid}-model` }, h("span", { class: "label" }, t("provider.model")),
        h("div", { class: "row gap" }, model, loadModels), models),
      showBase ? h("label", { class: "field", for: `${fid}-base` }, h("span", { class: "label" }, t("provider.base_url")), base,
        p.local ? h("span", { class: "small muted" }, t("provider.local_help")) : null) : null,
      p.needs_key || p.id === "custom" ? h("label", { class: "field", for: `${fid}-key` },
        h("span", { class: "label" }, t("provider.api_key")),
        h("div", { class: "row gap" }, key,
          p.has_key ? h("button", { type: "button", class: "btn btn-ghost btn-sm", on: { click: async () => {
            providers = (await del(`/api/providers/${p.id}/key`)).providers; await ctx.refreshState(); render();
          } } }, t("provider.remove_key")) : null),
        p.key_url ? h("a", { class: "small", href: p.key_url, target: "_blank", rel: "noopener noreferrer" }, t("provider.get_key"), " ", icon("external", 12)) : null) : null,
      !p.local ? h("div", { class: "field" }, h("span", { class: "label" }, t("provider.price")),
        h("div", { class: "row gap wrap" },
          h("label", { class: "field-inline", for: `${fid}-pin` }, h("span", { class: "small" }, t("provider.price_in")), pin),
          h("label", { class: "field-inline", for: `${fid}-pout` }, h("span", { class: "small" }, t("provider.price_out")), pout)),
        h("span", { class: "small muted" }, p.pricing && p.pricing[p.model] ? t("provider.price_known", { pin: p.pricing[p.model][0], pout: p.pricing[p.model][1] }) : t("provider.price_help"))) : null,
      h("div", { class: "row gap wrap" },
        h("button", { type: "button", class: "btn btn-secondary", on: { click: () => save(false) } }, t("action.save")),
        h("button", { type: "button", class: "btn btn-ghost", on: { click: () => save(true) } }, t("provider.save_test"))),
      result,
      h("p", { class: "small muted" }, p.local ? t("provider.privacy_local") : t("provider.privacy_cloud", { name: p.label })));
  }

  // -------------------------------------------------------------- analysis
  function analysisSection(s) {
    const a = s.settings.analysis;
    const num = (id, label, value, min, max, help) => h("label", { class: "field", for: id },
      h("span", { class: "label" }, label), h("input", { class: "input input-num", type: "number", id, min, max, value }),
      help ? h("span", { class: "small muted" }, help) : null);
    const meta = h("input", { type: "checkbox", id: "send-meta", class: "switch-input", checked: a.send_metadata, disabled: !s.local });
    const form = h("form", { class: "grid-form", on: { submit: async (e) => {
      e.preventDefault();
      const f = e.currentTarget;
      try {
        await ctx.saveSettings({ analysis: {
          batch_size: f.querySelector("#a-batch").value, concurrency: f.querySelector("#a-conc").value,
          max_chars: f.querySelector("#a-chars").value, ...(s.local ? { send_metadata: meta.checked } : {}),
        }, lyrics: { workers: f.querySelector("#l-workers").value } });
        ctx.toast(t("settings.saved"), "success");
      } catch (err) { ctx.toast(ctx.errorText(err), "error"); }
    } } },
    num("a-batch", t("settings.batch_size"), a.batch_size, 1, 50, t("settings.batch_help")),
    num("a-conc", t("settings.concurrency"), a.concurrency, 1, 8, t("settings.concurrency_help")),
    num("a-chars", t("settings.max_chars"), a.max_chars, 500, 12000, t("settings.max_chars_help")),
    num("l-workers", t("settings.lyrics_workers"), s.settings.lyrics.workers, 1, 8, null),
    h("div", { class: "field span-2" },
      h("label", { class: "switch", for: "send-meta" }, meta, h("span", { class: "switch-ui", "aria-hidden": "true" }), h("span", {}, t("settings.send_meta"))),
      h("span", { class: "small muted" }, t("settings.send_meta_help"))),
    h("div", { class: "span-2" }, h("button", { class: "btn btn-secondary", type: "submit" }, t("action.save"))));
    const yt = toggle("ytmusic", t("settings.ytmusic"), s.ytmusic ? t("settings.ytmusic_help") : t("settings.ytmusic_off"),
      !!s.settings.lyrics.ytmusic, (v) => ({ lyrics: { ytmusic: v } }), { disabled: !s.ytmusic || !s.local });
    const ne = toggle("netease", t("settings.netease"), t("settings.netease_help"),
      !!s.settings.lyrics.netease, (v) => ({ lyrics: { netease: v } }), { disabled: !s.local });
    const cov = s.settings.covers || { enabled: true };
    const covers = h("div", {},
      toggle("covers-on", t("settings.covers"), t("settings.covers_help"), cov.enabled !== false,
        (v) => ({ covers: { enabled: v } }), { disabled: !s.local }),
      s.art ? h("p", { class: "small muted" }, t("settings.covers_count", { n: s.art.with_art, total: s.art.tracks })) : null,
      h("button", { type: "button", class: "btn btn-ghost btn-sm", disabled: cov.enabled === false, on: { click: (e) => {
        e.currentTarget.disabled = true;
        ctx.startJob("art").catch((err) => ctx.toast(ctx.errorText(err), "error"));
      } } }, icon("refresh", 14), h("span", {}, t("job.start.art"))));
    return section("analysis", t("settings.analysis"), form, h("div", { class: "fineprint" }, yt, ne, covers));
  }

  // ----------------------------------------------------------------- phone
  function phone(s) {
    if (s.hosted) {
      return section("phone", t("settings.phone"),
        h("p", {}, t("settings.hosted_at", { url: s.hosted.base_url })),
        h("p", { class: "small muted" }, t("settings.hosted_identity", { email: s.hosted.email || "?" })));
    }
    if (!s.local) {
      return section("phone", t("settings.phone"), h("p", {}, t("settings.phone_paired")));
    }
    if (!lan || !lan.lan) {
      return section("phone", t("settings.phone"),
        h("p", {}, t("settings.phone_off")),
        h("pre", { class: "code" }, "undertone web --lan"),
        h("p", { class: "small muted" }, t("settings.phone_https")));
    }
    const code = lan.code || "";
    return section("phone", t("settings.phone"),
      h("div", { class: "phone-pair" },
        h("img", { class: "qr", src: `/api/lan/qr.svg?c=${code}`, width: 220, height: 220, alt: t("settings.qr_alt", { url: lan.url }) }),
        h("div", {},
          pairSteps(lan, ctx),
          h("p", { class: "pair-code num", "aria-label": t("settings.pair_code_label", { code: code.split("").join(" ") }) }, `${code.slice(0, 4)} ${code.slice(4)}`),
          h("p", { class: "small muted" }, t("settings.devices", { n: lan.devices })),
          !lan.https ? h("p", { class: "small muted" }, t("settings.phone_https")) : null,
          h("div", { class: "row gap wrap" },
            h("button", { type: "button", class: "btn btn-ghost btn-sm", on: { click: async () => { lan = { ...lan, ...(await post("/api/lan/rotate", {})) }; render(); } } }, t("settings.new_code")),
            h("button", { type: "button", class: "btn btn-ghost btn-sm", on: { click: async () => {
              if (!(await ctx.dialog({ title: t("settings.revoke_title"), body: t("settings.revoke_body"), danger: true, confirmLabel: t("settings.revoke") }))) return;
              lan = { ...lan, ...(await post("/api/lan/rotate", { revoke: true })) }; render();
            } } }, t("settings.revoke"))))));
  }

  // ------------------------------------------------------------- devices
  function devices(s) {
    const signOut = h("button", { type: "button", class: "btn btn-ghost", on: { click: async () => {
      try { await post("/api/session/logout"); } catch { /* signed out either way */ }
      ctx.app.session = { authenticated: false, lan: ctx.app.session?.lan };
      ctx.navigate("#/pair");
    } } }, t("devices.sign_out"));
    if (!s.local) return section("sessions", t("settings.sessions"), h("p", { class: "small muted" }, t("devices.this_phone")), h("div", {}, signOut));
    const list = h("ul", { class: "session-list" }, h("li", { class: "small muted" }, t("action.loading")));
    const kindLabel = (k) => t(`devices.kind.${k}`, {}, k);
    let showAll = false;
    async function load(data) {
      try {
        const { sessions: all } = data || await get("/api/sessions");
        // This browser first, then newest; a long list folds after six.
        const sorted = [...all].sort((a, b) => (b.current - a.current) || ((b.created || 0) - (a.created || 0)));
        const sessions = showAll ? sorted : sorted.slice(0, 6);
        const more = sorted.length > sessions.length
          ? h("li", {}, h("button", { type: "button", class: "btn btn-ghost btn-sm", on: { click: () => { showAll = true; load({ sessions: all }); } } },
            t("devices.show_all", { n: sorted.length })))
          : null;
        replace(list, sessions.map((x) => h("li", { class: "session-row" },
          h("div", { class: "session-main" },
            h("span", { class: "session-kind" }, kindLabel(x.kind), x.current ? h("span", { class: "pill pill-ok" }, t("devices.current")) : null),
            h("span", { class: "small muted", dir: "auto" }, [x.email, x.client, x.created ? t("devices.since", { date: fmtDate(x.created * 1000, true) }) : null].filter(Boolean).join(" · "))),
          x.current ? null : h("button", { type: "button", class: "btn btn-ghost btn-sm", "aria-label": t("devices.revoke_label", { kind: kindLabel(x.kind), client: x.client || "" }),
            on: { click: async () => {
              try { await load(await del(`/api/sessions/${encodeURIComponent(x.id)}`)); ctx.toast(t("devices.revoked"), "success"); }
              catch (e) { ctx.toast(ctx.errorText(e), "error"); }
            } } }, t("devices.revoke")))), more);
      } catch (e) { replace(list, h("li", { class: "small", dir: "auto" }, ctx.errorText(e))); }
    }
    load();
    return section("sessions", t("settings.sessions"), h("p", { class: "small muted" }, t("devices.help")), list, h("div", {}, signOut));
  }

  // --------------------------------------------------------------- spotify
  function spotifySection(s) {
    const cid = h("input", { class: "input", type: "text", id: "cid", autocomplete: "off", spellcheck: "false", maxlength: 32,
      placeholder: s.client_id_set ? t("spotify.cid_saved") : "0123456789abcdef0123456789abcdef" });
    return section("spotify", t("settings.spotify"),
      h("p", {}, s.logged_in ? t("spotify.signed_in") : t("spotify.signed_out")),
      s.logged_in && !s.scopes_ok ? h("p", { class: "small notice-inline" }, t("spotify.rescope")) : null,
      h("div", { class: "row gap wrap" },
        s.local ? h("button", { type: "button", class: "btn btn-secondary", disabled: !s.client_id_set, on: { click: signIn } },
          s.logged_in ? t("spotify.sign_in_again") : t("spotify.sign_in")) : h("p", { class: "small muted" }, t("spotify.local_only")),
        s.logged_in ? h("button", { type: "button", class: "btn btn-ghost", on: { click: async () => { await post("/api/spotify/logout"); await ctx.refreshState(); render(); } } }, t("spotify.sign_out")) : null),
      h("label", { class: "field", for: "cid" }, h("span", { class: "label" }, t("spotify.client_id")),
        h("div", { class: "row gap" }, cid, h("button", { type: "button", class: "btn btn-ghost", on: { click: async () => {
          try { await post("/api/spotify/client-id", { client_id: cid.value.trim() }); await ctx.refreshState(); ctx.toast(t("settings.saved"), "success"); render(); }
          catch (e) { ctx.toast(ctx.errorText(e), "error"); }
        } } }, t("action.save")))),
      h("p", { class: "small muted" }, t("spotify.redirect_is"), " ", h("code", {}, s.redirect_uri)),
      h("div", { class: "fineprint" }, toggle("auto-delete", t("spotify.auto_delete"), t("spotify.auto_delete_help"),
        !!(s.settings.spotify && s.settings.spotify.auto_delete_on_revoke), (v) => ({ spotify: { auto_delete_on_revoke: v } }), { disabled: !s.local })));
  }

  async function signIn() {
    try {
      const { url } = await post("/api/spotify/login");
      window.open(url, "_blank", "noopener");
      ctx.toast(t("spotify.finish_in_tab"), "info");
      const until = Date.now() + 5 * 60 * 1000;
      const timer = setInterval(async () => {
        const st = await ctx.refreshState().catch(() => null);
        if ((st && st.logged_in && st.scopes_ok) || Date.now() > until) { clearInterval(timer); render(); }
      }, 2500);
    } catch (e) { ctx.toast(ctx.errorText(e), "error"); }
  }

  // --------------------------------------------------------------- privacy
  function privacy(s) {
    return section("privacy", t("settings.privacy"),
      h("ul", { class: "plain-list" },
        h("li", {}, icon("shield", 16), h("span", {}, t("privacy.local"))),
        h("li", {}, icon("lyrics", 16), h("span", {}, t("privacy.lyrics"))),
        h("li", {}, icon("sparkle", 16), h("span", {}, t("privacy.ai"))),
        h("li", {}, icon("key", 16), h("span", {}, t("privacy.keys")))),
      s.hosted ? toggle("full-lyrics", t("privacy.full_lyrics"), t("privacy.full_lyrics_help"),
        !!s.settings.lyrics.full_view_hosted, (v) => ({ lyrics: { full_view_hosted: v } }), { disabled: !s.local }) : null,
      s.data_dir ? h("p", { class: "small muted" }, t("privacy.data_dir"), " ", h("code", {}, s.data_dir)) : null,
      h("button", { type: "button", class: "btn btn-danger", on: { click: async () => {
        const ok = await ctx.dialog({ title: t("privacy.delete_title"), body: t("privacy.delete_body"), confirmLabel: t("privacy.delete"), danger: true, requireText: "DELETE" });
        if (!ok) return;
        try { await post("/api/data/delete", { confirm: "DELETE" }); sessionStorage.clear(); await ctx.refreshState(); ctx.toast(t("privacy.deleted"), "success"); render(); }
        catch (e) { ctx.toast(ctx.errorText(e), "error"); }
      } } }, icon("trash", 16), h("span", {}, t("privacy.delete"))));
  }

  function about(s) {
    const ext = (href, text) => h("a", { href, target: "_blank", rel: "noopener", class: "link-arrow" }, text, icon("external", 14));
    return section("about", t("settings.about"),
      h("p", { class: "small" }, t("about.version", { v: s.version })),
      h("p", { class: "small" }, t("about.made_by")),
      h("div", { class: "row gap wrap about-links" }, ext("https://eclipsemods.com", t("about.site")), ext(SOURCE_URL, t("about.source"))),
      h("p", { class: "small" }, t("about.author")),
      h("div", { class: "row gap wrap about-links" },
        ext("https://git.eclipsemods.com/ReSo7200", "ReSo7200"),
        ext("https://github.com/ReSo72", t("about.github")),
        ext("https://discord.com/users/921662483712864306", t("about.discord")),
        ext("https://t.me/abdul00xa", t("about.telegram"))),
      h("p", { class: "small muted" }, t("brand.spotify_notice")),
      h("p", { class: "small muted" }, t("about.licence")));
  }
}
