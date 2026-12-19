// JSON API client: adds the CSRF header, turns errors into readable messages.

function cookie(name) {
  const m = document.cookie.match(new RegExp(`(?:^|; )${name}=([^;]*)`));
  return m ? decodeURIComponent(m[1]) : "";
}

export class ApiError extends Error {
  constructor(message, status, code) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

const listeners = new Set();
export function onAuthLost(fn) { listeners.add(fn); }

export async function api(path, { method = "GET", body, signal } = {}) {
  const headers = { Accept: "application/json" };
  if (method !== "GET") {
    headers["Content-Type"] = "application/json";
    headers["X-CSRF-Token"] = cookie("ml_csrf");
  }
  let res;
  try {
    res = await fetch(path, {
      method, headers, signal, credentials: "same-origin",
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch (e) {
    if (e.name === "AbortError") throw e;
    throw new ApiError("offline", 0, "offline");
  }
  let data = null;
  try { data = await res.json(); } catch { data = null; }
  if (!res.ok) {
    const err = new ApiError((data && data.error) || `HTTP ${res.status}`, res.status, data && data.code);
    if (res.status === 401 && err.code === "auth") listeners.forEach((fn) => fn());
    throw err;
  }
  return data;
}

export const get = (p, o) => api(p, o);
export const post = (p, body, o) => api(p, { ...o, method: "POST", body: body || {} });
export const put = (p, body) => api(p, { method: "PUT", body: body || {} });
export const del = (p, body) => api(p, { method: "DELETE", body: body || {} });
