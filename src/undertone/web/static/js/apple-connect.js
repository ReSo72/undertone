// Connect Apple Music. This page is sandboxed (opaque origin): it never calls Undertone's API.
// It reads the developer token from the page, asks MusicKit for a Music User Token, and posts it
// to the window that opened it (Settings), which verifies a one-time nonce and saves it.
// The script is inlined in <head>, so it waits for the document before touching it.
let msg, btn;
const meta = (name) => (document.querySelector(`meta[name="${name}"]`) || {}).content || "";

async function ready() {
  msg = document.getElementById("msg");
  btn = document.getElementById("go");
  const opener = window.opener;
  if (!opener) { msg.textContent = "Open this page from Undertone: Settings, Music sources, Apple Music."; return; }
  try {
    await window.MusicKit.configure({ developerToken: meta("ut-dev-token"), app: { name: "Undertone", build: "1.1.0" } });
    msg.textContent = "Ready. Sign in with your Apple ID to let Undertone read your library and create playlists.";
    btn.disabled = false;
    btn.addEventListener("click", async () => {
      btn.disabled = true;
      try {
        const token = await window.MusicKit.getInstance().authorize();
        // Only the Undertone page that opened us (exact origin) receives the token.
        opener.postMessage({ type: "undertone-apple-token", nonce: meta("ut-nonce"), token }, meta("ut-app-origin"));
        msg.textContent = "Done. Undertone is saving the connection; this window can be closed.";
        setTimeout(() => window.close(), 1500);
      } catch (e) {
        msg.textContent = `Apple Music sign-in failed: ${e && e.message ? e.message : e}`;
        btn.disabled = false;
      }
    });
  } catch (e) {
    msg.textContent = `Can't start MusicKit: ${e && e.message ? e.message : e}`;
  }
}

// MusicKit (async) may load before or after the document is parsed: start once both have happened.
let kitLoaded = false, domReady = document.readyState !== "loading", started = false;
function maybeStart() {
  if (window.MusicKit) kitLoaded = true;
  if (kitLoaded && domReady && !started) { started = true; ready(); }
}
document.addEventListener("musickitloaded", () => { kitLoaded = true; maybeStart(); }, { once: true });
document.addEventListener("DOMContentLoaded", () => { domReady = true; maybeStart(); }, { once: true });
maybeStart();
