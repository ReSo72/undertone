// Song covers. Images come only from Undertone itself (/api/art, cached server-side), never from a
// third-party host. The mood swatch sits underneath as the fallback: the image fades in over it once
// loaded, and is removed if it fails, so there is never a broken-image icon or a layout jump.
import { h } from "./dom.js";
import { t } from "./i18n.js";
import { swatch } from "./moods.js";

function artUrl(item, s) {
  return `/api/art/${encodeURIComponent(item.id)}?s=${s}&v=${encodeURIComponent(item.art)}`;
}

// size: CSS pixels. labelled: a meaningful image (song page) gets alt text; in lists the title is
// right next to it, so the image is decorative (alt="").
export function cover(item, size = 36, { labelled = false, eager = false } = {}) {
  const box = h("span", { class: "cover", style: { "--cover": `${size}px` } }, swatch(item.moods || {}, size));
  if (!item.art) return box;
  const alt = labelled ? t("cover.alt", { title: item.title || "", artist: (item.artists || []).join(", ") }) : "";
  const img = h("img", {
    class: "cover-img", alt, width: size, height: size, decoding: "async", loading: eager ? "eager" : "lazy",
    src: artUrl(item, size <= 40 ? 64 : 300),
    srcset: `${artUrl(item, 64)} 64w, ${artUrl(item, 300)} 300w`, sizes: `${size}px`,
  });
  img.addEventListener("load", () => box.classList.add("has-img"), { once: true });
  img.addEventListener("error", () => img.remove(), { once: true });
  box.append(img);
  return box;
}
