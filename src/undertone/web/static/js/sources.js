// Music platforms: names, short badges and the "open on <platform>" wording.
import { h } from "./dom.js";
import { t } from "./i18n.js";

export const SHORT = { spotify: "SP", youtube: "YT", apple: "AM", tidal: "TD", lastfm: "FM", local: "LF" };

export function platformName(id) {
  return t(`source.name.${id}`, {}, id);
}

// Small text badges for every platform a song is on (screen readers get the full names).
export function sourceBadges(list) {
  const ids = [...new Set((list || []).map((s) => s.source))];
  if (!ids.length) return null;
  return h("span", { class: "src-badges", role: "img", "aria-label": t("source.on", { list: ids.map(platformName).join(", ") }) },
    ids.map((id) => h("span", { class: ["src-badge", `src-${id}`], "aria-hidden": "true", title: platformName(id) }, SHORT[id] || id.slice(0, 2).toUpperCase())));
}

// Spotify's guidelines ask for "OPEN SPOTIFY"; other platforms get a plain "Open on …".
export function openLabel(id) {
  return id === "spotify" ? t("spotify.open") : t("source.open_on", { platform: platformName(id) });
}
