// Single place for all backend communication. The frontend never talks to
// the AI service, the database or AWS directly.

const API_BASE = (import.meta.env.VITE_API_BASE_URL || "/api").replace(/\/$/, "");
const TOKEN_KEY = "dusttrack.session";

export class ApiError extends Error {
  constructor(status, code, message) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

export function loadSession() {
  try {
    const session = JSON.parse(sessionStorage.getItem(TOKEN_KEY) || "null");
    if (session && new Date(session.expires_at) > new Date()) return session;
  } catch {
    /* corrupted storage: fall through */
  }
  sessionStorage.removeItem(TOKEN_KEY);
  return null;
}

export function saveSession(session) {
  sessionStorage.setItem(TOKEN_KEY, JSON.stringify(session));
}

export function clearSession() {
  sessionStorage.removeItem(TOKEN_KEY);
}

let onUnauthorized = () => {};
export function setUnauthorizedHandler(handler) {
  onUnauthorized = handler;
}

function resolveUrl(path) {
  return /^https?:\/\//.test(path) ? path : `${API_BASE}${path}`;
}

async function request(path, { method = "GET", body, headers = {}, raw = false, auth = true } = {}) {
  const session = loadSession();
  const finalHeaders = { ...headers };
  const isAbsolute = /^https?:\/\//.test(path);
  // Never send our token to third-party (e.g. presigned S3) URLs.
  if (auth && session && !isAbsolute) finalHeaders.Authorization = `Bearer ${session.access_token}`;
  let payload = body;
  if (body !== undefined && !(body instanceof Blob) && !(body instanceof ArrayBuffer)) {
    finalHeaders["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }

  let response;
  try {
    response = await fetch(resolveUrl(path), { method, headers: finalHeaders, body: payload });
  } catch {
    throw new ApiError(0, "NETWORK_ERROR", "Cannot reach the DustTrack API. Check your connection.");
  }

  if (raw && response.ok) return response;
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const err = data?.error || {};
    if (response.status === 401 && auth && path !== "/auth/login") onUnauthorized();
    throw new ApiError(response.status, err.code || "HTTP_ERROR", err.message || `Request failed (HTTP ${response.status})`);
  }
  return data;
}

export const api = {
  login: (username, password) => request("/auth/login", { method: "POST", body: { username, password }, auth: false }),
  me: () => request("/auth/me"),
  health: () => request("/health", { auth: false }),
  segments: () => request("/segments"),
  segment: (id) => request(`/segments/${encodeURIComponent(id)}`),
  createUploadUrl: (contentType) => request("/inspections/upload-url", { method: "POST", body: { content_type: contentType } }),
  uploadImage: (uploadUrl, blob, contentType) =>
    request(uploadUrl, { method: "PUT", body: blob, headers: { "Content-Type": contentType } }),
  createInspection: (payload) => request("/inspections", { method: "POST", body: payload }),
  inspections: (params = {}) => {
    const query = new URLSearchParams(Object.entries(params).filter(([, v]) => v !== "" && v != null)).toString();
    return request(`/inspections${query ? `?${query}` : ""}`);
  },
  inspection: (id) => request(`/inspections/${encodeURIComponent(id)}`),
  retry: (id) => request(`/inspections/${encodeURIComponent(id)}/retry`, { method: "POST" }),
  review: (id, severity, notes) =>
    request(`/inspections/${encodeURIComponent(id)}/review`, { method: "POST", body: { severity, notes } }),
  stats: () => request("/dashboard/stats"),
  imageBlob: async (imagePath) => (await request(imagePath, { raw: true })).blob()
};
