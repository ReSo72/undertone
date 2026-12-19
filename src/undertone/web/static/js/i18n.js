// English + Arabic UI strings. Arabic switches the whole document to RTL.
import { STRINGS as AR0 } from "./i18n-ar.js";
import { STRINGS as EN0 } from "./i18n-en.js";
import { STRINGS as AR_X } from "./i18n-extra-ar.js";
import { STRINGS as EN_X } from "./i18n-extra-en.js";

const EN = { ...EN0, ...EN_X };
const AR = { ...AR0, ...AR_X };

const DICTS = { en: EN, ar: AR };
let lang = "en";
window.__missingI18n = window.__missingI18n || new Set();

export function getLang() { return lang; }

export function setLang(l) {
  const next = DICTS[l] ? l : "en";
  const changed = next !== lang;
  lang = next;
  document.documentElement.lang = lang;
  document.documentElement.dir = lang === "ar" ? "rtl" : "ltr";
  if (changed && document.body && document.body.classList.contains("ready")) window.dispatchEvent(new Event("ml:lang"));
}

export function t(key, vars = {}, fallback) {
  let s = DICTS[lang][key];
  if (s === undefined) {
    s = EN[key];
    if (s === undefined) {
      if (fallback !== undefined) return fallback;
      window.__missingI18n.add(key);
      return key;
    }
    if (lang !== "en") window.__missingI18n.add(`${lang}:${key}`);
  }
  if (typeof s === "object") {  // plural forms keyed by Intl.PluralRules categories
    const n = Number(vars.n ?? vars.count ?? 0);
    s = s[n === 0 && s.zero ? "zero" : new Intl.PluralRules(lang).select(n)] ?? s.other;
  }
  return s.replace(/\{(\w+)\}/g, (_, k) => (vars[k] !== undefined && vars[k] !== null ? String(vars[k]) : ""));
}

const numFmt = () => new Intl.NumberFormat(lang === "ar" ? "ar-u-nu-latn" : "en");
export function fmtNum(n) { return numFmt().format(n || 0); }

export function fmtDate(ms, withTime = false) {
  const d = new Date(ms);
  const opts = withTime ? { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" } : { year: "numeric", month: "short", day: "numeric" };
  return new Intl.DateTimeFormat(lang === "ar" ? "ar-u-nu-latn" : "en", opts).format(d);
}
