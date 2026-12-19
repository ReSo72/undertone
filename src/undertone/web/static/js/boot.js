// Runs before the first paint (a tiny classic script, loaded blocking in <head>): puts back the
// theme, language and text direction from the last visit, and guesses whether this screen has the
// navigation, so the page never paints in the wrong theme, the wrong direction or the wrong layout.
// app.js takes over from here and corrects anything that changed.
(function () {
  var root = document.documentElement;
  var get = function (k) { try { return localStorage.getItem(k); } catch (e) { return null; } };
  var pref = get("ml-theme") || "system";
  var dark = pref === "dark" || (pref !== "light" && window.matchMedia("(prefers-color-scheme: dark)").matches);
  root.setAttribute("data-theme", dark ? "dark" : "light");
  var meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.setAttribute("content", dark ? "#131316" : "#e9e8e4");
  var lang = get("ml-lang") === "ar" ? "ar" : "en";
  root.lang = lang;
  root.dir = lang === "ar" ? "rtl" : "ltr";
  // Screens without the rail/tab bar: the wizard, pairing, and the first screen of a fresh install.
  var name = location.hash.replace(/^#\/?/, "").split(/[/?]/)[0];
  if (name === "welcome" || name === "pair" || get("ut-authed") === "0" || (!name && get("ut-onboarded") === "0")) {
    root.classList.add("no-nav");
  }
  // Arabic display and text faces are only fetched early for Arabic, before the CSS asks for them.
  if (lang === "ar" && document.currentScript) {
    var base = document.currentScript.src.replace(/js\/boot\.js(\?.*)?$/, "fonts/");
    ["readex-arabic.woff2", "lalezar-arabic.woff2"].forEach(function (f) {
      var link = document.createElement("link");
      link.rel = "preload"; link.as = "font"; link.type = "font/woff2"; link.crossOrigin = "anonymous";
      link.href = base + f;
      document.head.appendChild(link);
    });
  }
})();
