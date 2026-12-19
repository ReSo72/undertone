// Song page lyrics panel: synced (karaoke-style list) or plain lyrics, source credit, copy,
// "Find lyrics again", "Report wrong lyrics", paste, instrumental and .lrc download.
// Undertone plays no audio, so there is no moving highlight: a line is a tap-to-copy target, and its
// time opens the song on YouTube Music at that moment when the song is there.
import { post } from "../api.js";
import { h, icon, isRtlText, replace, RTL_LANGS } from "../dom.js";
import { t } from "../i18n.js";

const SOURCE_NAMES = {
  lrclib: "LRCLIB", netease: "NetEase Cloud Music", ytmusic: "YouTube Music", "lyrics.ovh": "lyrics.ovh",
};

export function sourceName(src) {
  if (!src) return "";
  return SOURCE_NAMES[src] || t(`lyrics.src.${src}`, {}, src);
}

function fmtTime(ms) {
  const s = Math.floor((ms || 0) / 1000);
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

async function copyText(ctx, text, okKey) {
  try { await navigator.clipboard.writeText(text); ctx.toast(t(okKey), "success"); }
  catch { ctx.toast(t("welcome.copy_failed"), "error"); }
}

// mode survives re-renders of the song page (per page load)
let preferPlain = false;

export function lyricsPanel(s, { ctx, id, setSong }) {
  const lang0 = (s.languages || [])[0] || "";
  const rtl = RTL_LANGS.has(lang0) || isRtlText(s.lyrics);
  const lines = Array.isArray(s.lyrics_lines) && s.lyrics_lines.length ? s.lyrics_lines : null;
  const hasText = !!(s.lyrics || lines);
  const yt = (s.sources || []).find((x) => x.source === "youtube" && x.url);
  const body = h("div", { class: "lyrics-body" });

  async function action(payload, btn) {
    if (btn) { btn.disabled = true; btn.classList.add("loading"); }
    try {
      const song = await post(`/api/tracks/${encodeURIComponent(id)}/lyrics`, payload);
      const found = song.lyrics_status === "found";
      ctx.toast(found ? (payload.action === "wrong" ? t("lyrics.next_found", { source: sourceName(song.lyrics_source) }) : t("song.lyrics_found"))
        : payload.action === "wrong" ? t("lyrics.no_other") : t(`lyrics.${song.lyrics_status}`), found ? "success" : "info");
      setSong(song);
    } catch (e) {
      ctx.toast(ctx.errorText(e), "error");
      if (btn) { btn.disabled = false; btn.classList.remove("loading"); }
    }
  }

  async function paste() {
    const ta = h("textarea", { class: "input", rows: 10, dir: "auto", "aria-label": t("song.paste_label") });
    const ok = await ctx.dialog({ title: t("song.paste_title"), body: h("div", {}, h("p", { class: "small muted" }, t("song.paste_help")),
      h("p", { class: "small muted" }, t("lyrics.paste_lrc")), ta), confirmLabel: t("action.save"), focus: ta });
    if (ok && ta.value.trim()) action({ text: ta.value });
  }

  async function reportWrong(btn) {
    const ok = await ctx.dialog({ title: t("lyrics.wrong_title"), body: t("lyrics.wrong_body", { source: sourceName(s.lyrics_source) }),
      confirmLabel: t("lyrics.wrong_confirm") });
    if (ok) action({ action: "wrong" }, btn);
  }

  const plainText = () => s.lyrics || (lines || []).map((l) => l.text).join("\n");

  function syncedList() {
    return h("ol", { class: ["lyrics-synced", rtl && "rtl"], lang: lang0 || null, dir: rtl ? "rtl" : "ltr", "aria-label": t("lyrics.synced_label") },
      lines.map((ln) => {
        if (!ln.text) return h("li", { class: "lyric-gap", "aria-hidden": "true" }, h("span", { class: "lyric-time num", dir: "ltr", translate: "no" }, fmtTime(ln.t)), h("span", { class: "lyric-text" }, "♪"));
        const secs = Math.floor(ln.t / 1000);
        const time = yt
          ? h("a", { class: "lyric-time num", dir: "ltr", translate: "no", href: `${yt.url}${yt.url.includes("?") ? "&" : "?"}t=${secs}`, target: "_blank", rel: "noopener noreferrer",
            "aria-label": t("lyrics.open_at", { time: fmtTime(ln.t) }) }, fmtTime(ln.t))
          : h("span", { class: "lyric-time num", dir: "ltr", translate: "no" }, fmtTime(ln.t));
        return h("li", { class: "lyric-line" }, time,
          // the line isolates its own direction; alignment follows the list (RTL for Arabic songs)
          h("button", { type: "button", class: "lyric-text", title: t("lyrics.tap_copy"),
            on: { click: () => copyText(ctx, ln.text, "lyrics.line_copied") } }, h("bdi", { dir: "auto" }, ln.text)));
      }));
  }

  function plainBlock() {
    return h("div", { class: ["lyrics", rtl && "rtl"], lang: lang0 || null, dir: rtl ? "rtl" : "auto" },
      plainText().split(/\n{2,}/).map((stanza) => h("p", {}, stanza.split("\n").map((line, i, arr) => [h("span", { dir: "auto" }, line), i < arr.length - 1 ? h("br") : null]))));
  }

  function renderBody() {
    if (!hasText) {
      replace(body, h("div", { class: "empty small" }, h("p", {}, t(`lyrics.${s.lyrics_status}`))));
      return;
    }
    replace(body, lines && !preferPlain ? syncedList() : plainBlock());
  }

  const viewSwitch = lines ? h("div", { class: "seg", role: "radiogroup", "aria-label": t("lyrics.view") },
    [["synced", t("lyrics.synced")], ["plain", t("lyrics.plain")]].map(([v, label]) => h("span", { class: "seg-opt" },
      h("input", { type: "radio", name: "lyr-view", id: `lyr-view-${v}`, value: v, checked: (v === "plain") === preferPlain,
        on: { change: () => { preferPlain = v === "plain"; renderBody(); } } }),
      h("label", { for: `lyr-view-${v}` }, label)))) : null;

  const badge = hasText ? h("span", { class: ["pill", lines && "pill-ok"] }, lines ? t("lyrics.badge_synced") : t("lyrics.badge_plain")) : null;
  const src = s.lyrics_source;
  const credit = src && s.lyrics_status !== "error" ? h("p", { class: "small muted lyrics-credit" },
    t("lyrics.from"), " ",
    s.lyrics_url ? h("a", { href: s.lyrics_url, target: "_blank", rel: "noopener noreferrer" }, sourceName(src), " ", icon("external", 12)) : h("span", {}, sourceName(src)),
    s.lyrics_wrong ? h("span", {}, ` · ${t("lyrics.skipped", { n: s.lyrics_wrong })}`) : null) : null;

  const btn = (ic, label, onClick, extra = {}) => h("button", { type: "button", class: "btn btn-ghost btn-sm", ...extra, on: { click: onClick } }, icon(ic, 16), h("span", {}, label));
  const tools = h("div", { class: "row gap wrap lyrics-tools" },
    hasText ? btn("copy", t("action.copy"), () => copyText(ctx, plainText(), "lyrics.copied")) : null,
    btn("refresh", t("lyrics.find_again"), (e) => action({ action: "refetch" }, e.currentTarget)),
    hasText && src && src !== "manual" ? btn("alert", t("lyrics.report_wrong"), (e) => reportWrong(e.currentTarget)) : null,
    btn("edit", t("song.paste"), paste),
    s.lyrics_status !== "instrumental" ? btn("wave", t("song.mark_instrumental"), (e) => action({ instrumental: true }, e.currentTarget)) : null,
    hasText && !s.lyrics_truncated ? h("a", { class: "btn btn-ghost btn-sm", href: `/api/tracks/${encodeURIComponent(id)}/lyrics.lrc`, download: "" },
      icon("down", 16), h("span", {}, t("lyrics.download_lrc"))) : null);

  renderBody();
  return h("section", { class: "panel song-lyrics", "aria-labelledby": "lyr-h" },
    h("div", { class: "panel-head" }, h("div", { class: "row gap wrap" }, h("h2", { class: "h3", id: "lyr-h" }, t("song.lyrics")), badge), viewSwitch),
    credit, tools, body,
    s.lyrics_truncated ? h("p", { class: "notice small" }, icon("lyrics", 16), h("span", {}, t("song.lyrics_truncated"))) : null,
    h("p", { class: "small muted fineprint" }, t("song.lyrics_notice")));
}
