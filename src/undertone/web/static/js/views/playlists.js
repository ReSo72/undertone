// History of playlists created with Undertone.
import { del, get } from "../api.js";
import { h, icon, replace } from "../dom.js";
import { t, fmtDate } from "../i18n.js";
import { drawCover } from "../moods.js";
import { openLabel, platformName } from "../sources.js";

export async function mount(root, ctx) {
  const list = h("ul", { class: "pl-grid" });
  root.append(h("div", { class: "page page-playlists" },
    h("header", { class: "page-head" }, h("h1", { class: "display" }, t("playlists.title")), h("p", { class: "lede" }, t("playlists.lede"))),
    list));

  async function load() {
    const { playlists } = await get("/api/playlists");
    if (!playlists.length) {
      replace(list, h("li", { class: "empty empty-stage" }, icon("playlists", 28), h("p", { class: "empty-title" }, t("playlists.empty_title")),
        h("p", {}, t("playlists.empty_body")), h("a", { class: "btn btn-primary", href: "#/build" }, t("playlists.build_first"))));
      return;
    }
    replace(list, playlists.map(card));
  }

  function card(p) {
    const canvas = h("canvas", { width: 320, height: 320, class: "pl-cover", role: "img", "aria-label": t("build.cover_label") });
    drawCover(canvas, { name: p.name, moods: p.colors && p.colors.length ? p.colors : ["calm"], seed: p.id });
    return h("li", { class: "pl-card" },
      canvas,
      h("div", { class: "pl-body" },
        h("h2", { class: "h3 pl-name", dir: "auto" }, p.name),
        p.prompt ? h("p", { class: "small pl-prompt", dir: "auto" }, `“${p.prompt}”`) : null,
        h("p", { class: "small muted" }, t("playlists.meta", { n: p.track_ids.length, date: fmtDate(p.created_at * 1000) }),
          ` · ${platformName(p.destination || "spotify")}`,
          p.public ? ` · ${t("playlists.public")}` : ` · ${t("playlists.private")}`),
        h("div", { class: "row gap wrap pl-actions" },
          p.url ? h("a", { class: ["btn", "btn-sm", (p.destination || "spotify") === "spotify" ? "btn-spotify" : "btn-secondary"], href: p.url, target: "_blank", rel: "noopener noreferrer" },
            h("span", {}, openLabel(p.destination || "spotify")), icon("external", 14)) : null,
          p.prompt ? h("button", { type: "button", class: "btn btn-ghost btn-sm", on: { click: () => rebuild(p) } }, icon("refresh", 14), h("span", {}, t("playlists.rebuild"))) : null,
          h("button", { type: "button", class: "btn btn-ghost btn-sm", on: { click: () => remove(p) } }, icon("trash", 14), h("span", {}, t("playlists.remove"))))));
  }

  function rebuild(p) {
    const draft = { prompt: p.prompt, size: p.track_ids.length || 30, tracks: [], alternates: [], intent: null, name: "", description: "",
      isPublic: false, seed: 1, colors: [], dirty: false, created: null, source: "local", nameEdited: false };
    sessionStorage.setItem("ml-draft", JSON.stringify(draft));
    ctx.navigate("#/build");
  }

  async function remove(p) {
    const box = h("input", { type: "checkbox", id: "unfollow" });
    const ok = await ctx.dialog({
      title: t("playlists.remove_title", { name: p.name }),
      body: h("div", {}, h("p", {}, t("playlists.remove_body")),
        (p.destination || "spotify") === "spotify" ? h("label", { class: "check", for: "unfollow" }, box, h("span", {}, t("playlists.also_unfollow"))) : null),
      confirmLabel: t("playlists.remove"), danger: true,
    });
    if (!ok) return;
    try {
      const r = await del(`/api/playlists/${p.id}`, { unfollow: box.checked });
      ctx.toast(r.unfollowed ? t("playlists.removed_unfollowed") : t("playlists.removed"), "success");
      load();
    } catch (e) { ctx.toast(ctx.errorText(e), "error"); }
  }

  await load();
}
