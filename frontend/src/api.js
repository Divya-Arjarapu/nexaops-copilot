// The backend address is read from /config.json so you can change it on GitHub without rebuilding anything.
let API = "http://localhost:8000";

export async function loadConfig() {
  try {
    const res = await fetch("/config.json", { cache: "no-store" });
    const cfg = await res.json();
    if (cfg.apiUrl) API = cfg.apiUrl.replace(/\/$/, "");
  } catch {
    /* keep default */
  }
}

export function getSession() {
  try {
    return JSON.parse(localStorage.getItem("nexaops_session") || "null");
  } catch {
    return null;
  }
}

export function setSession(session) {
  try {
    if (session) localStorage.setItem("nexaops_session", JSON.stringify(session));
    else localStorage.removeItem("nexaops_session");
  } catch {
    /* storage blocked */
  }
}

export async function api(path, { method = "GET", body, form } = {}) {
  const session = getSession();
  const headers = {};
  if (session?.token) headers.Authorization = `Bearer ${session.token}`;
  if (body) headers["Content-Type"] = "application/json";
  const res = await fetch(`${API}${path}`, {
    method,
    headers,
    body: form || (body ? JSON.stringify(body) : undefined),
  });
  if (res.status === 401 && path !== "/api/auth/login") {
    setSession(null);
    window.location.reload();
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || `Request failed (${res.status})`);
  return data;
}
