import axios from 'axios';

/**
 * Axios API client.
 *
 * - Base URL comes from `VITE_API_URL` (spec 2.2: https://api.yourshop.lk/api).
 * - Access/refresh JWTs are kept in localStorage (spec 7.2: acceptable for v1;
 *   httpOnly cookie can be adopted later without changing call sites).
 * - On 401 the client refreshes once via `POST /api/auth/refresh/` and retries
 *   the original request; concurrent 401s share a single refresh promise.
 * - If refresh fails, tokens are cleared and an `auth:logout` event fires so
 *   AuthContext can redirect to /login.
 */

export const API_BASE_URL = (import.meta.env.VITE_API_URL || 'https://api.yourshop.lk/api').replace(/\/+$/, '');

const ACCESS_TOKEN_KEY = 'yourshop.access';
const REFRESH_TOKEN_KEY = 'yourshop.refresh';

const hasStorage = () => typeof window !== 'undefined' && typeof window.localStorage !== 'undefined';

export function getAccessToken() {
  return hasStorage() ? window.localStorage.getItem(ACCESS_TOKEN_KEY) : null;
}

export function getRefreshToken() {
  return hasStorage() ? window.localStorage.getItem(REFRESH_TOKEN_KEY) : null;
}

/** @param {{ access?: string|null, refresh?: string|null }} tokens */
export function setTokens({ access, refresh }) {
  if (!hasStorage()) return;
  if (access) window.localStorage.setItem(ACCESS_TOKEN_KEY, access);
  if (refresh) window.localStorage.setItem(REFRESH_TOKEN_KEY, refresh);
}

export function clearTokens() {
  if (!hasStorage()) return;
  window.localStorage.removeItem(ACCESS_TOKEN_KEY);
  window.localStorage.removeItem(REFRESH_TOKEN_KEY);
}

export function forceLogout() {
  clearTokens();
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new Event('auth:logout'));
  }
}

/* ------------------------------- attendance ------------------------------- */
const SHOP_DEVICE_KEY = 'nivora.shopDevice';
/** Requests count as "in use" for this long after the last input. */
const IN_USE_MS = 60 * 1000;
const PING_EVERY_MS = 2 * 60 * 1000;

let lastInput = 0;
let lastPing = 0;

/** `{ id, token }` when this browser is a registered shop computer. */
export function getShopDevice() {
  if (!hasStorage()) return null;
  try {
    return JSON.parse(window.localStorage.getItem(SHOP_DEVICE_KEY));
  } catch {
    return null;
  }
}

export function setShopDevice(device) {
  if (!hasStorage()) return;
  if (device) window.localStorage.setItem(SHOP_DEVICE_KEY, JSON.stringify(device));
  else window.localStorage.removeItem(SHOP_DEVICE_KEY);
}

export const api = axios.create({
  baseURL: API_BASE_URL,
  timeout: 20000,
});

// Attach bearer token to every outgoing request.
api.interceptors.request.use((config) => {
  const token = getAccessToken();
  if (token) {
    config.headers = config.headers || {};
    config.headers.Authorization = `Bearer ${token}`;
  }
  // Only while somebody is at the screen: background refreshes of an idle tab
  // must not move the employee's end time.
  const device = getShopDevice();
  if (device && Date.now() - lastInput < IN_USE_MS) {
    config.headers['X-Shop-Device'] = device.token;
  }
  return config;
});

function noteInput() {
  const now = Date.now();
  lastInput = now;
  if (now - lastPing < PING_EVERY_MS || !getShopDevice() || !getAccessToken()) return;
  lastPing = now;
  api.post('/attendance/ping/').catch(() => {});
}

if (typeof window !== 'undefined') {
  ['pointerdown', 'pointermove', 'keydown', 'wheel', 'touchstart'].forEach((type) => {
    window.addEventListener(type, noteInput, { capture: true, passive: true });
  });
}

let refreshPromise = null;

async function refreshAccessToken() {
  const refreshToken = getRefreshToken();
  if (!refreshToken) {
    throw new Error('No refresh token');
  }
  // Plain axios (not `api`) so the refresh call never re-enters this flow.
  const response = await axios.post(`${API_BASE_URL}/auth/refresh/`, { refresh: refreshToken });
  const data = response.data || {};
  setTokens({ access: data.access, refresh: data.refresh || refreshToken });
  return data.access;
}

api.interceptors.response.use(
  (response) => response,
  async (error) => {
    const original = error.config;
    const status = error.response ? error.response.status : null;
    const url = (original && original.url) || '';
    const isAuthCall = /\/auth\/(login|refresh)\/?$/.test(url);

    if (status === 401 && original && !original._retry && !isAuthCall) {
      original._retry = true;
      try {
        if (!refreshPromise) {
          refreshPromise = refreshAccessToken().finally(() => {
            refreshPromise = null;
          });
        }
        const newAccess = await refreshPromise;
        original.headers = original.headers || {};
        original.headers.Authorization = `Bearer ${newAccess}`;
        return api(original);
      } catch (refreshError) {
        forceLogout();
        return Promise.reject(refreshError);
      }
    }

    return Promise.reject(error);
  }
);

/** Extract a human-readable error message from an API error response. */
export function apiErrorMessage(error, fallback = 'Something went wrong. Please try again.') {
  const data = error && error.response && error.response.data;
  if (!data) return error && error.message === 'Network Error' ? 'Cannot reach the server. Check your connection.' : fallback;
  if (typeof data === 'string') return data;
  if (data.detail) return data.detail;
  if (data.non_field_errors && data.non_field_errors.length) return data.non_field_errors.join(' ');
  const firstKey = Object.keys(data)[0];
  if (firstKey) {
    const value = data[firstKey];
    if (Array.isArray(value)) return `${firstKey}: ${value.join(' ')}`;
    if (typeof value === 'string') return `${firstKey}: ${value}`;
  }
  return fallback;
}
