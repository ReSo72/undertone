// First-run wizard: platforms, Spotify app + sign-in (if chosen), AI provider, first sync.
import { get, post, put } from "../api.js";
import { h, icon, replace } from "../dom.js";
import { t } from "../i18n.js";
import { platformName } from "../sources.js";
import { credit } from "../app.js";

const STEPS = ["intro", "platforms", "spotify", "signin", "ai", "sync"];
const PLATFORMS = ["spotify", "youtube", "apple", "tidal", "lastfm", "local"];
const chosen = () => { try { return JSON.parse(localStorage.getItem("ut-platforms")) || ["spotify"]; } catch { return ["spotify"]; } };

export async function mount(root, ctx) {
  let step = Math.max(0, STEPS.indexOf(ctx.params[0] || "intro"));
  let timer = null;
  const page = h("div", { class: "page page-welcome" });
  root.append(page);
  render();

  function go(i) {
    const forward = i > step;
    i = Math.max(0, Math.min(STEPS.length - 1, i));
    // Spotify's two steps only when Spotify was picked.
    while (["spotify", "signin"].includes(STEPS[i]) && !chosen().includes("spotify")) i += forward ? 1 : -1;
    step = i;
    history.pushState(null, "", `#/welcome/${STEPS[step]}`); // so the browser's Back goes to the previous step
    render();
    page.querySelector("h1")?.focus();
  }

  function progress() {
    return h("ol", { class: "steps", "aria-label": t("welcome.progress") }, STEPS.map((s, i) =>
      h("li", { class: ["step", i === step && "current", i < step && "done"], "aria-current": i === step ? "step" : null },
        h("span", { class: "step-n num", "aria-hidden": "true" }, i < step ? icon("check", 14) : String(i + 1)),
        h("span", { class: "step-label" }, t(`welcome.step.${s}`)))));
  }

  function nav(nextLabel, onNext, { canSkip = false, nextDisabled = false } = {}) {
    return h("div", { class: "wizard-nav" },
      step > 0 ? h("button", { type: "button", class: "btn btn-ghost", on: { click: () => go(step - 1) } }, t("action.back")) : h("span"),
      h("div", { class: "row gap" },
        canSkip ? h("button", { type: "button", class: "btn btn-ghost", on: { click: () => go(step + 1) } }, t("welcome.skip")) : null,
        h("button", { type: "button", class: "btn btn-primary", disabled: nextDisabled, on: { click: onNext } }, nextLabel)));
  }

  function render() {
    clearInterval(timer);
    const s = ctx.app.state;
    const body = {
      intro: () => [
        h("h1", { class: "display" }, t("welcome.title")),
        h("p", { class: "lede" }, t("welcome.lede")),
        h("ul", { class: "plain-list welcome-points" },
          h("li", {}, icon("library", 18), h("span", {}, t("welcome.point1"))),
          h("li", {}, icon("sparkle", 18), h("span", {}, t("welcome.point2"))),
          h("li", {}, icon("build", 18), h("span", {}, t("welcome.point3"))),
          h("li", {}, icon("shield", 18), h("span", {}, t("welcome.point4")))),
        nav(t("welcome.start"), () => go(1))],
      platforms: () => {
        const picked = new Set(chosen());
        return [
          h("h1", { class: "display" }, t("welcome.platforms_title")),
          h("p", { class: "lede" }, t("welcome.platforms_lede")),
          h("div", { class: "choice-grid", role: "group", "aria-label": t("welcome.platforms_title") }, PLATFORMS.map((id) =>
            h("label", { class: "choice", for: `w-pl-${id}` },
              h("input", { type: "checkbox", id: `w-pl-${id}`, checked: picked.has(id), on: { change: (e) => {
                if (e.currentTarget.checked) picked.add(id); else picked.delete(id);
                localStorage.setItem("ut-platforms", JSON.stringify([...picked]));
              } } }),
              h("span", { class: "choice-title" }, platformName(id)),
              h("span", { class: "small muted" }, t(`welcome.platform.${id}`))))),
          h("p", { class: "small muted" }, t("welcome.platforms_note")),
          nav(t("action.continue"), () => go(step + 1))];
      },
      spotify: () => {
        const cid = h("input", { class: "input", id: "w-cid", type: "text", maxlength: 32, autocomplete: "off", spellcheck: "false",
          placeholder: s.client_id_set ? t("spotify.cid_saved") : "0123456789abcdef0123456789abcdef", "aria-describedby": "w-cid-help" });
        const copyBtn = h("button", { type: "button", class: "btn btn-ghost btn-sm", on: { click: async () => {
          try { await navigator.clipboard.writeText(s.redirect_uri); ctx.toast(t("welcome.copied"), "success"); }
          catch { ctx.toast(t("welcome.copy_failed"), "error"); }
        } } }, icon("copy", 16), h("span", {}, t("action.copy")));
        return [
          h("h1", { class: "display" }, t("welcome.spotify_title")),
          h("ol", { class: "how" },
            h("li", {}, t("welcome.spotify_1"), " ", h("a", { href: "https://developer.spotify.com/dashboard", target: "_blank", rel: "noopener noreferrer" }, "developer.spotify.com/dashboard", icon("external", 12))),
            h("li", {}, t("welcome.spotify_2"), h("div", { class: "copy-row" }, h("code", { class: "code-inline", dir: "ltr" }, s.redirect_uri), copyBtn)),
            h("li", {}, t("welcome.spotify_3")),
            h("li", {}, t("welcome.spotify_4"))),
          h("p", { class: "small muted" }, t("welcome.spotify_limits")),
          h("label", { class: "field", for: "w-cid" }, h("span", { class: "label" }, t("spotify.client_id")), cid,
            h("span", { class: "small muted", id: "w-cid-help" }, t("welcome.cid_help"))),
          nav(t("action.continue"), async () => {
            if (cid.value.trim()) {
              try { await post("/api/spotify/client-id", { client_id: cid.value.trim() }); await ctx.refreshState(); }
              catch (e) { ctx.toast(ctx.errorText(e), "error"); cid.focus(); return; }
            } else if (!ctx.app.state.client_id_set) { ctx.toast(t("welcome.need_cid"), "error"); cid.focus(); return; }
            go(step + 1);
          })];
      },
      signin: () => {
        const statusP = h("p", { role: "status", class: s.logged_in ? "ok-text" : "" }, s.logged_in ? t("spotify.signed_in") : t("welcome.signin_waiting"));
        if (!s.logged_in) {
          timer = setInterval(async () => {
            const st = await ctx.refreshState().catch(() => null);
            if (st && st.logged_in) { clearInterval(timer); render(); }
          }, 2500);
        }
        return [
          h("h1", { class: "display" }, t("welcome.signin_title")),
          h("p", { class: "lede" }, t("welcome.signin_lede")),
          s.local
            ? h("button", { type: "button", class: "btn btn-secondary btn-lg", on: { click: async () => {
              try { const { url } = await post("/api/spotify/login"); window.open(url, "_blank", "noopener"); }
              catch (e) { ctx.toast(ctx.errorText(e), "error"); }
            } } }, s.logged_in ? t("spotify.sign_in_again") : t("spotify.sign_in"))
            : h("p", { class: "notice" }, t("spotify.local_only")),
          statusP,
          nav(t("action.continue"), () => go(step + 1), { canSkip: !s.logged_in, nextDisabled: !s.logged_in })];
      },
      ai: () => {
        const choices = [
          ["anthropic", t("welcome.ai_anthropic")], ["openai", t("welcome.ai_openai")], ["gemini", t("welcome.ai_gemini")],
          ["ollama", t("welcome.ai_ollama")], ["lmstudio", t("welcome.ai_lmstudio")], ["claude_code", t("welcome.ai_claude_code")],
        ];
        const keyIn = h("input", { class: "input", type: "password", id: "w-key", autocomplete: "off", placeholder: t("provider.key_placeholder") });
        let chosen = s.settings.provider;
        const keyField = h("label", { class: "field", for: "w-key" }, h("span", { class: "label" }, t("provider.api_key")), keyIn,
          h("span", { class: "small muted" }, t("welcome.key_note")));
        const updateKeyField = () => { keyField.hidden = ["ollama", "lmstudio", "claude_code"].includes(chosen); };
        const cards = h("div", { class: "choice-grid", role: "radiogroup", "aria-label": t("settings.provider") }, choices.map(([id, desc]) =>
          h("label", { class: "choice", for: `w-p-${id}` },
            h("input", { type: "radio", name: "w-prov", id: `w-p-${id}`, value: id, checked: id === chosen, on: { change: () => { chosen = id; updateKeyField(); } } }),
            h("span", { class: "choice-title" }, t(`provider.name.${id}`)),
            h("span", { class: "small muted" }, desc))));
        updateKeyField();
        return [
          h("h1", { class: "display" }, t("welcome.ai_title")),
          h("p", { class: "lede" }, t("welcome.ai_lede")),
          cards, keyField,
          h("p", { class: "small muted" }, t("welcome.ai_more")),
          nav(t("action.continue"), async () => {
            try {
              const body = { activate: true };
              if (keyIn.value) body.api_key = keyIn.value;
              await put(`/api/providers/${chosen}`, body);
              await ctx.refreshState();
              go(step + 1);
            } catch (e) { ctx.toast(ctx.errorText(e), "error"); }
          })];
      },
      sync: () => {
        const box = h("div", { class: "sync-box", "aria-live": "polite" });
        const off = ctx.onJobs((jobs) => {
          const running = jobs.find((j) => j.status === "running");
          replace(box, running ? h("p", {}, t(`job.kind.${running.kind}`), ": ", h("span", { class: "num" }, running.message || "…"))
            : h("p", { class: "small muted" }, t("welcome.sync_idle", { n: ctx.app.state.counts.liked_songs })));
        });
        root.addEventListener("ml:leave", off, { once: true });
        const others = chosen().filter((id) => id !== "spotify");
        const anyConnected = (s.sources || []).some((x) => x.library && x.connected);
        return [
          h("h1", { class: "display" }, t("welcome.sync_title")),
          h("p", { class: "lede" }, t("welcome.sync_lede")),
          others.length ? h("div", { class: "notice" }, icon("library", 18), h("div", {},
            h("p", {}, t("welcome.other_platforms", { list: others.map(platformName).join(", ") })),
            h("a", { class: "link-arrow", href: "#/settings?s=sources" }, t("welcome.open_sources"), icon("chevron", 14)))) : null,
          h("div", { class: "row gap wrap" },
            h("button", { type: "button", class: "btn btn-secondary", disabled: !anyConnected, on: { click: () => ctx.startJob("sync").catch((e) => ctx.toast(ctx.errorText(e), "error")) } }, t("job.start.sync")),
            h("button", { type: "button", class: "btn btn-ghost", on: { click: () => ctx.startJob("lyrics").catch((e) => ctx.toast(ctx.errorText(e), "error")) } }, t("job.start.lyrics"))),
          box,
          h("p", { class: "small muted" }, t("welcome.sync_then")),
          nav(t("welcome.finish"), async () => {
            await ctx.saveSettings({ onboarded: true });
            ctx.navigate("#/status");
          })];
      },
    }[STEPS[step]]();
    replace(page, progress(), h("div", { class: "wizard-card" }, body), credit("credit welcome-credit"));
  }
  return () => { clearInterval(timer); root.dispatchEvent(new Event("ml:leave")); };
}
