// Song detail: lyrics (lyrics-panel.js), analysis, re-analyse, edit/override.
import { get, post, put } from "../api.js";
import { autoDir, fmtDuration, h, icon, replace } from "../dom.js";
import { t } from "../i18n.js";
import { cover } from "../covers.js";
import { COLORS, MOODS, moodName } from "../moods.js";
import { openLabel, platformName } from "../sources.js";
import { lyricsPanel } from "./lyrics-panel.js";

export async function mount(root, ctx) {
  const id = ctx.params[0];
  let song = await get(`/api/tracks/${encodeURIComponent(id)}`);
  const page = h("div", { class: "page page-song" });
  root.append(page);
  render();

  function render() {
    const s = song;
    let edit = { moods: { ...s.moods }, themes: [...(s.themes || [])], energy: s.energy, languages: [...(s.languages || [])], summary: s.summary || "" };
    let dirty = false;
    const saveBtn = h("button", { type: "button", class: "btn btn-primary", disabled: true, on: { click: save } }, t("song.save"));
    const markDirty = () => { dirty = true; saveBtn.disabled = false; };

    // mood editor: radio groups on the fixed 0-3 scale
    const moodEditor = h("div", { class: "mood-editor" }, MOODS.map((m) => {
      const name = `m-${m}`;
      return h("fieldset", { class: "mood-edit" },
        h("legend", { class: "mood-edit-name" }, h("span", { class: "dot", style: { "--tape": COLORS[m] } }), moodName(m)),
        h("div", { class: "mood-edit-opts" }, [0, 1, 2, 3].map((v) => {
          const rid = `${name}-${v}`;
          return h("span", { class: "mood-opt", style: { "--tape": COLORS[m] } },
            h("input", { type: "radio", name, id: rid, value: v, checked: (edit.moods[m] || 0) === v,
              on: { change: () => { edit.moods[m] = v; markDirty(); } } }),
            h("label", { for: rid, "aria-label": `${moodName(m)} ${v}` }, String(v)));
        })));
    }));

    const themeInput = h("input", { class: "input", type: "text", placeholder: t("song.add_theme"), "aria-label": t("song.add_theme"),
      on: { keydown: (e) => { if (e.key === "Enter") { e.preventDefault(); addTheme(); } } } });
    const themeBox = h("div", { class: "chips" });
    function renderThemes() {
      replace(themeBox, edit.themes.map((th, i) => h("span", { class: "chip chip-static", dir: "auto" }, th,
        h("button", { type: "button", class: "chip-x", "aria-label": t("action.remove_item", { item: th }),
          on: { click: () => { edit.themes.splice(i, 1); markDirty(); renderThemes(); } } }, icon("close", 12)))));
    }
    function addTheme() {
      const v = themeInput.value.trim().toLowerCase();
      if (v && !edit.themes.includes(v) && edit.themes.length < 8) { edit.themes.push(v); markDirty(); renderThemes(); }
      themeInput.value = "";
    }
    renderThemes();
    autoDir(themeInput);

    const energyGroup = h("div", { class: "seg energy-seg", role: "radiogroup", "aria-label": t("song.energy") }, [1, 2, 3, 4, 5].map((v) => {
      const rid = `en-${v}`;
      return h("span", { class: "seg-opt" },
        h("input", { type: "radio", name: "energy", id: rid, value: v, checked: edit.energy === v, on: { change: () => { edit.energy = v; markDirty(); } } }),
        h("label", { for: rid }, String(v)));
    }));
    const summaryEl = h("textarea", { class: "input", rows: 2, maxlength: 400, value: edit.summary, dir: "auto", id: "song-summary",
      on: { input: () => { edit.summary = summaryEl.value; markDirty(); } } });
    const langEl = h("input", { class: "input", type: "text", value: edit.languages.join(", "), id: "song-langs", "aria-describedby": "langs-help",
      on: { input: () => { edit.languages = langEl.value.split(/[\s,]+/).filter(Boolean).map((x) => x.toLowerCase().slice(0, 3)); markDirty(); } } });

    async function save() {
      saveBtn.disabled = true;
      try {
        song = await put(`/api/tracks/${encodeURIComponent(id)}/analysis`, edit);
        ctx.toast(t("song.saved"), "success");
        render();
      } catch (e) { ctx.toast(ctx.errorText(e), "error"); saveBtn.disabled = !dirty; }
    }

    async function reanalyse(btn) {
      // Saved edits are overwritten too, not only unsaved ones: say so before it happens.
      if ((dirty || s.edited) && !(await ctx.dialog({ title: t("song.discard_title"),
        body: s.edited ? t("song.overwrite_body") : t("song.discard_body"), confirmLabel: t("song.reanalyse"), danger: !!s.edited }))) return;
      btn.disabled = true; btn.classList.add("loading");
      try {
        song = await post(`/api/tracks/${encodeURIComponent(id)}/reanalyse`);
        ctx.toast(t("song.reanalysed"), "success");
        render();
      } catch (e) {
        ctx.toast(ctx.errorText(e), "error");
        btn.disabled = false; btn.classList.remove("loading");
      }
    }

    const reBtn = h("button", { type: "button", class: "btn btn-secondary", on: { click: (e) => reanalyse(e.currentTarget) } },
      icon("sparkle", 18), h("span", {}, t("song.reanalyse_with", { provider: ctx.app.state.settings.provider_label })));
    replace(page,
      h("nav", { class: "crumbs" }, h("a", { href: "#/library", class: "link-back" }, icon("back", 18), h("span", {}, t("song.back")))),
      h("header", { class: "song-head" },
        h("div", { class: "song-id" },
          cover(s, 112, { labelled: true, eager: true }),
          h("div", {},
            h("h1", { class: "display song-title", dir: "auto" }, s.title),
            h("p", { class: "lede", dir: "auto" }, s.artists.join(", "), s.album ? h("span", { class: "muted" }, ` · ${s.album}`) : null),
            h("p", { class: "small muted" }, [fmtDuration(s.duration_ms), s.explicit ? t("song.explicit") : null, s.edited ? t("library.edited") : null].filter(Boolean).join(" · ")))),
        h("div", { class: "row gap wrap song-links" }, (s.sources || []).filter((x) => x.url).map((x) =>
          h("a", { class: ["btn", x.source === "spotify" ? "btn-spotify" : "btn-secondary"], href: x.url, target: "_blank", rel: "noopener noreferrer" },
            h("span", {}, openLabel(x.source)), icon("external", 16))),
          (s.sources || []).some((x) => x.source === "local") ? h("span", { class: "pill" }, platformName("local")) : null)),
      h("div", { class: "song-grid" },
        lyricsPanel(s, { ctx, id, setSong: (next) => { song = next; render(); } }),
        h("section", { class: "panel song-analysis", "aria-labelledby": "an-h" },
          h("div", { class: "panel-head" }, h("h2", { class: "h3", id: "an-h" }, t("song.analysis")), reBtn),
          s.analysed
            ? h("p", { class: "small muted" }, t("song.analysis_meta", { basis: t(`basis.${s.basis}`), conf: Math.round((s.confidence || 0) * 100), by: s.model || s.provider || "?" }))
            : h("p", { class: "notice small" }, t("song.not_analysed")),
          h("label", { class: "field", for: "song-summary" }, h("span", { class: "label" }, t("song.summary")), summaryEl),
          h("div", { class: "field" }, h("span", { class: "label" }, t("song.themes")), themeBox, themeInput),
          h("div", { class: "row gap wrap" },
            h("div", { class: "field" }, h("span", { class: "label", id: "en-lbl" }, t("song.energy")), energyGroup),
            h("label", { class: "field", for: "song-langs" }, h("span", { class: "label" }, t("song.languages")), langEl,
              h("span", { class: "small muted", id: "langs-help" }, t("song.languages_help")))),
          h("div", { class: "field" }, h("span", { class: "label" }, t("song.moods")), moodEditor),
          h("div", { class: "row gap sticky-actions" }, saveBtn,
            h("span", { class: "small muted" }, t("song.edit_note"))))));
  }
}
