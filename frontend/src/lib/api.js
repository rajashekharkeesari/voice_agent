// Shared API base helper, auth token storage, & formatters for the Next.js frontend.

export const API_BASE = (process.env.NEXT_PUBLIC_API_URL || "").replace(/\/+$/, "");
const KEY_STORAGE = "sessions-api-key";
export const AUTH_TOKEN_KEY = "carevoice-auth-token";
export const AUTH_USER_KEY = "carevoice-auth-user";

export function apiUrl(path) {
  const normalized = path.startsWith("/") ? path : `/${path}`;
  return `${API_BASE}${normalized}`;
}

export function getAuthToken() {
  if (typeof window === "undefined") return null;
  return localStorage.getItem(AUTH_TOKEN_KEY) || sessionStorage.getItem(KEY_STORAGE);
}

export function getStoredUser() {
  if (typeof window === "undefined") return null;
  try {
    const raw = localStorage.getItem(AUTH_USER_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

export function saveAuthSession(token, user) {
  if (typeof window === "undefined") return;
  localStorage.setItem(AUTH_TOKEN_KEY, token);
  localStorage.setItem(AUTH_USER_KEY, JSON.stringify(user));
}

export function clearAuthSession() {
  if (typeof window === "undefined") return;
  localStorage.removeItem(AUTH_TOKEN_KEY);
  localStorage.removeItem(AUTH_USER_KEY);
}

export async function apiFetch(path, options = {}) {
  const url = apiUrl(path);
  const token = getAuthToken();
  const headers = {
    ...(options.body ? { "Content-Type": "application/json" } : {}),
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
    ...(options.headers || {}),
  };

  // Default 15s request timeout unless caller supplies its own AbortSignal.
  const controller = !options.signal ? new AbortController() : null;
  const timeoutId = controller ? setTimeout(() => controller.abort(), 15000) : null;

  try {
    const response = await fetch(url, {
      ...options,
      headers,
      signal: options.signal || controller?.signal,
    });
    if (!response.ok) {
      let message = `HTTP ${response.status} (${path})`;
      try {
        const data = await response.json();
        if (data?.detail) message = data.detail;
      } catch {
        // ignore non-JSON error
      }
      const err = new Error(message);
      err.status = response.status;
      throw err;
    }
    return response.json();
  } finally {
    if (timeoutId) clearTimeout(timeoutId);
  }
}

export const formatRupees = (value, digits = 4) => `₹${(value || 0).toFixed(digits)}`;
export const formatNumber = (value) => (value || 0).toLocaleString("en-IN");
export const formatSeconds = (ms) => `${((ms || 0) / 1000).toFixed(1)}s`;

export function formatDuration(totalSeconds) {
  const total = Math.floor(totalSeconds || 0);
  const mm = String(Math.floor(total / 60)).padStart(2, "0");
  const ss = String(total % 60).padStart(2, "0");
  return `${mm}:${ss}`;
}

export function formatLocalTime(isoTime) {
  if (!isoTime) return "";
  return new Date(isoTime).toLocaleString("en-IN", {
    day: "2-digit",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });
}
