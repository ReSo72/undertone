// The mood vocabulary rendered as spike tape: every mood owns one fluorescent
// tape colour, always shown with its name (colour is never the only signal).
import { h, icon, svg } from "./dom.js";
import { t } from "./i18n.js";

export const MOODS = [
  "sadness", "heartbreak", "longing", "nostalgia", "loneliness",
  "love", "romance", "happiness", "hope", "empowerment",
  "anger", "party", "calm", "spiritual", "patriotic",
];

export const COLORS = {
  sadness: "#4d7cff", heartbreak: "#ec3a6e", longing: "#9b6bff", nostalgia: "#d9a441",
  loneliness: "#7f9db0", love: "#ff5c8a", romance: "#ff9fbf", happiness: "#ffd23f",
  hope: "#7bd88f", empowerment: "#ff7a1a", anger: "#ff4433", party: "#14d4d4",
  calm: "#8fd3c1", spiritual: "#efe2bf", patriotic: "#2fbf71",
};

export function moodName(m) { return t(`mood.${m}`); }

export function topMoods(moods, n = 3, min = 1) {
  return Object.entries(moods || {}).filter(([, v]) => v >= min).sort((a, b) => b[1] - a[1]).slice(0, n);
}

// A strip of tape: <span class="tape" style="--tape:#hex">sadness 3</span>
export function tape(mood, level, { small = false, removable = null } = {}) {
  const label = level === undefined || level === null ? moodName(mood) : `${moodName(mood)} ${level}`;
  const el = h("span", {
    class: ["tape", small && "tape-sm", level !== undefined && level !== null && `tape-l${level}`],
    style: { "--tape": COLORS[mood] || "#999" },
  }, label);
  if (removable) {
    el.append(h("button", {
      type: "button", class: "tape-x", "aria-label": t("action.remove_item", { item: moodName(mood) }),
      on: { click: removable },
    }, icon("close", 12)));
  }
  return el;
}

// Structured reasons from the server, rendered in the UI language.
export function reasonText(r) {
  if (typeof r === "string") return r;
  if (r.type === "mood") return `${moodName(r.mood)} ${r.level}`;
  if (r.type === "theme") return t("reason.theme", { text: r.text });
  if (r.type === "about") return t("reason.about", { text: r.text });
  return r.text || "";
}

export function tapeRow(moods, n = 3) {
  const top = topMoods(moods, n);
  if (!top.length) return h("span", { class: "muted small" }, t("library.no_moods"));
  return h("span", { class: "tape-row" }, top.map(([m, v]) => tape(m, v, { small: true })));
}

// Fixed 0-3 scale bar, identical everywhere so songs compare at a glance.
export function moodBar(mood, level) {
  return h("div", { class: "moodbar", role: "img", "aria-label": `${moodName(mood)}: ${level} / 3` },
    h("span", { class: "moodbar-name" }, moodName(mood)),
    h("span", { class: "moodbar-track" },
      [1, 2, 3].map((i) => h("span", { class: ["moodbar-seg", i <= level && "on"], style: { "--tape": COLORS[mood] } }))),
    h("span", { class: "moodbar-val num" }, String(level)));
}

export function energyPips(e) {
  if (!e) return h("span", { class: "muted small" }, "–");
  return h("span", { class: "pips", role: "img", "aria-label": t("song.energy_of", { n: e }) },
    [1, 2, 3, 4, 5].map((i) => h("span", { class: ["pip", i <= e && "on"] })));
}

// Small square swatch: the song's top moods as stacked tape bands.
export function swatch(moods, size = 36) {
  const top = topMoods(moods, 3);
  const s = svg("svg", { viewBox: "0 0 36 36", width: size, height: size, class: "swatch", "aria-hidden": "true" });
  s.append(svg("rect", { width: 36, height: 36, rx: 6, fill: "var(--swatch-bg)" }));
  if (!top.length) {
    s.append(svg("path", { d: "M10 18h16", stroke: "var(--ink-3)", "stroke-width": 2, "stroke-linecap": "round" }));
    return s;
  }
  top.forEach(([m, v], i) => {
    const y = 7 + i * 9;
    const w = 10 + v * 6;
    s.append(svg("rect", { x: 5, y, width: w, height: 6, rx: 1, fill: COLORS[m], transform: `rotate(${i % 2 ? 3 : -3} 18 ${y + 3})` }));
  });
  return s;
}

// --------------------------------------------------------------- cover art
// Tape strips crossed on a stage-floor square, the name on a masking-tape label.
function rng(seed) {
  let x = seed >>> 0 || 1;
  return () => { x ^= x << 13; x ^= x >>> 17; x ^= x << 5; return ((x >>> 0) % 10000) / 10000; };
}

function tapeStrip(ctx, x, y, len, w, angle, color, r) {
  ctx.save();
  ctx.translate(x, y);
  ctx.rotate(angle);
  ctx.beginPath();
  const jag = (side) => {
    const steps = 6;
    for (let i = 0; i <= steps; i++) {
      const yy = -w / 2 + (w * i) / steps;
      const xx = side * (len / 2) + (r() - 0.5) * 10 * side;
      if (i === 0 && side === -1) ctx.moveTo(xx, yy); else ctx.lineTo(xx, yy);
    }
  };
  jag(-1);
  ctx.lineTo(len / 2, w / 2);
  const stepsBack = 6;
  for (let i = stepsBack; i >= 0; i--) {
    const yy = -w / 2 + (w * i) / stepsBack;
    ctx.lineTo(len / 2 + (r() - 0.5) * 10, yy);
  }
  ctx.closePath();
  ctx.fillStyle = color;
  ctx.shadowColor = "rgba(0,0,0,.45)";
  ctx.shadowBlur = 14;
  ctx.shadowOffsetY = 6;
  ctx.fill();
  ctx.shadowColor = "transparent";
  const g = ctx.createLinearGradient(0, -w / 2, 0, w / 2);
  g.addColorStop(0, "rgba(255,255,255,.22)");
  g.addColorStop(0.45, "rgba(255,255,255,0)");
  g.addColorStop(1, "rgba(0,0,0,.12)");
  ctx.fillStyle = g;
  ctx.fill();
  ctx.restore();
}

export async function drawCover(canvas, { name = "", moods = ["calm"], seed = 1 } = {}) {
  const S = canvas.width;
  const ctx = canvas.getContext("2d");
  const r = rng(seed * 7919 + name.length * 31);
  ctx.fillStyle = "#141416";
  ctx.fillRect(0, 0, S, S);
  // floor grain
  for (let i = 0; i < 900; i++) {
    ctx.fillStyle = `rgba(255,255,255,${r() * 0.035})`;
    ctx.fillRect(r() * S, r() * S, 1 + r() * 2, 1);
  }
  const list = moods.length ? moods : ["calm"];
  const strips = Math.max(3, Math.min(5, list.length + 1));
  for (let i = 0; i < strips; i++) {
    const m = list[i % list.length];
    const angle = (r() - 0.5) * 1.6 + (i % 2 ? Math.PI / 2 : 0);
    tapeStrip(ctx, S * (0.25 + r() * 0.5), S * (0.2 + r() * 0.45), S * (0.9 + r() * 0.5), S * (0.1 + r() * 0.05),
      angle, COLORS[m] || "#ffd23f", r);
  }
  if (name) {
    try { await document.fonts.load(`800 ${Math.round(S / 9)}px "Big Shoulders Display"`); } catch { /* offline */ }
    const label = name.length > 28 ? name.slice(0, 27) + "…" : name;
    const rtl = /[\u0590-\u08ff]/.test(label);
    let size = Math.round(S / 9);
    ctx.font = `800 ${size}px "Big Shoulders Display", "Lalezar", "Readex Pro", sans-serif`;
    while (ctx.measureText(label).width > S * 0.78 && size > 18) {
      size -= 2;
      ctx.font = `800 ${size}px "Big Shoulders Display", "Lalezar", "Readex Pro", sans-serif`;
    }
    const tw = ctx.measureText(label).width;
    const pad = size * 0.45;
    ctx.save();
    ctx.translate(S * 0.07, S * 0.8);
    ctx.rotate(-0.035);
    ctx.fillStyle = "#f4f4f1";
    ctx.shadowColor = "rgba(0,0,0,.4)";
    ctx.shadowBlur = 10;
    ctx.shadowOffsetY = 4;
    ctx.fillRect(0, -size * 0.95, tw + pad * 2, size * 1.35);
    ctx.shadowColor = "transparent";
    ctx.fillStyle = "#141414";
    ctx.textBaseline = "alphabetic";
    ctx.direction = rtl ? "rtl" : "ltr";
    ctx.textAlign = rtl ? "right" : "left";
    ctx.fillText(label, rtl ? pad + tw : pad, size * 0.18);
    ctx.restore();
  }
}

export function coverJpegBase64(canvas) {
  for (const q of [0.86, 0.75, 0.6, 0.45]) {
    const data = canvas.toDataURL("image/jpeg", q).split(",")[1];
    if (data.length < 250000) return data;
  }
  return null;
}
