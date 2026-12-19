// Offline shell: the app's own files are cached; the API is never cached
// (it holds private data and must always be live).
const VERSION = "Undertone-v1.1.0-5";
const SHELL = [
  "/",
  "/manifest.webmanifest",
  "/static/css/app.css",
  "/static/js/boot.js",
  "/static/css/extras.css",
  "/static/js/app.js",
  "/static/js/api.js",
  "/static/js/dom.js",
  "/static/js/i18n.js",
  "/static/js/i18n-en.js",
  "/static/js/i18n-ar.js",
  "/static/js/i18n-extra-en.js",
  "/static/js/i18n-extra-ar.js",
  "/static/js/sources.js",
  "/static/js/moods.js",
  "/static/js/covers.js",
  "/static/js/views/build.js",
  "/static/js/views/library.js",
  "/static/js/views/song.js",
  "/static/js/views/lyrics-panel.js",
  "/static/js/views/settings-extra.js",
  "/static/js/views/playlists.js",
  "/static/js/views/status.js",
  "/static/js/views/settings.js",
  "/static/js/views/welcome.js",
  "/static/js/views/pair.js",
  "/static/fonts/readex-latin.woff2",
  "/static/fonts/readex-latin-ext.woff2",
  "/static/fonts/readex-arabic.woff2",
  "/static/fonts/bigshoulders-latin.woff2",
  "/static/fonts/bigshoulders-latin-ext.woff2",
  "/static/fonts/lalezar-arabic.woff2",
  "/static/icons/icon.svg",
  "/static/icons/icon-192.png",
  "/static/img/tape-end-l.svg",
  "/static/img/tape-end-r.svg",
];

self.addEventListener("install", (event) => {
  // No skipWaiting here: an update waits until the page offers "Reload" and the user takes it.
  event.waitUntil(caches.open(VERSION).then((c) => c.addAll(SHELL)));
});

self.addEventListener("message", (event) => {
  if (event.data === "skip-waiting") self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(caches.keys()
    .then((keys) => Promise.all(keys.filter((k) => k !== VERSION).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (event.request.method !== "GET" || url.origin !== location.origin) return;
  if (url.pathname.startsWith("/api/") || url.pathname === "/callback") return; // always network
  // Network first for the shell (fresh after updates), cache as offline fallback.
  event.respondWith(
    fetch(event.request)
      .then((res) => {
        if (res.ok && (url.pathname === "/" || url.pathname.startsWith("/static/"))) {
          const copy = res.clone();
          caches.open(VERSION).then((c) => c.put(event.request, copy));
        }
        return res;
      })
      .catch(() => caches.match(event.request).then((hit) => hit || caches.match("/")))
  );
});
