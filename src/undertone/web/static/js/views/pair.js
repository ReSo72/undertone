// Pair a phone with the desktop (LAN mode).
import { get, post } from "../api.js";
import { h, icon } from "../dom.js";
import { t } from "../i18n.js";
import { credit, refreshState, pollJobs } from "../app.js";

export async function mount(root, ctx) {
  const fromLink = (ctx.params[0] || "").replace(/[^A-Za-z0-9]/g, "");
  const input = h("input", { class: "input pair-input num", id: "pair-code", type: "text", inputmode: "text", autocomplete: "one-time-code",
    autocapitalize: "characters", spellcheck: "false", maxlength: 9, value: fromLink, "aria-describedby": "pair-help" });
  const status = h("p", { class: "small", role: "status" });
  const btn = h("button", { type: "submit", class: "btn btn-primary btn-lg" }, t("pair.connect"));

  async function submit(e) {
    if (e) e.preventDefault();
    btn.disabled = true;
    status.textContent = t("pair.connecting");
    try {
      await post("/api/pair", { code: input.value });
      ctx.app.session = await get("/api/session");
      await refreshState();
      pollJobs();
      history.replaceState(null, "", "#/build");
      ctx.navigate("#/build");
    } catch (err) {
      status.textContent = err.status === 403 ? t("pair.wrong") : ctx.errorText(err);
      btn.disabled = false;
      input.select();
    }
  }

  const session = ctx.app.session || {};
  if (session.authenticated) { ctx.navigate("#/build"); return; }
  // On the computer itself, a browser signs in only through the launch link `undertone web` prints.
  const onDesktop = ["127.0.0.1", "localhost", "[::1]", "::1"].includes(location.hostname);
  if (onDesktop && !fromLink) {
    root.append(h("div", { class: "page page-pair" },
      h("div", { class: "wizard-card pair-card" },
        icon("key", 32),
        h("h1", { class: "display" }, t("launch.title")),
        h("p", { class: "lede" }, t("launch.lede")),
        h("pre", { class: "code", dir: "ltr" }, `undertone web\n  ${location.origin}/?token=…`),
        h("p", { class: "small muted" }, t("launch.help")),
        h("button", { type: "button", class: "btn", on: { click: () => location.reload() } }, t("launch.reload"))),
      credit("credit welcome-credit")));
    return;
  }
  root.append(h("div", { class: "page page-pair" },
    h("div", { class: "wizard-card pair-card" },
      icon("phone", 32),
      h("h1", { class: "display" }, t("pair.title")),
      session.lan === false
        ? h("p", {}, t("pair.not_lan"))
        : h("form", { on: { submit } },
          h("p", { class: "lede" }, t("pair.lede")),
          h("label", { class: "field", for: "pair-code" }, h("span", { class: "label" }, t("pair.code")), input,
            h("span", { class: "small muted", id: "pair-help" }, t("pair.help"))),
          btn, status)),
    credit("credit welcome-credit")));
  if (fromLink.length >= 8) submit();
  else input.focus();
}
