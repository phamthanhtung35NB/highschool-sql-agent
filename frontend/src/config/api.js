// Thin fetch wrapper: base URL, bearer token, timeout, readable errors.

export const API_BASE = (import.meta.env.VITE_API_URL || '/api').replace(/\/$/, '');

// A CPU-hosted model can take over a minute; give up after three.
const TIMEOUT_MS = 180_000;
const TOKEN_KEY = 'hsa_token';

export function getToken() {
  try {
    return sessionStorage.getItem(TOKEN_KEY);
  } catch {
    return null;
  }
}

export function setToken(token) {
  try {
    if (token) sessionStorage.setItem(TOKEN_KEY, token);
    else sessionStorage.removeItem(TOKEN_KEY);
  } catch {
    // Storage blocked (private mode): the session just will not survive a reload.
  }
}

export class ApiError extends Error {
  constructor(status, message, body) {
    super(message);
    this.status = status;
    this.body = body;
  }
}

export async function fetchJson(path, { method = 'GET', body, signal } = {}) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(new Error('timeout')), TIMEOUT_MS);
  signal?.addEventListener('abort', () => controller.abort(signal.reason));

  const token = getToken();
  let response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      method,
      headers: {
        Accept: 'application/json',
        ...(body ? { 'Content-Type': 'application/json' } : {}),
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      body: body ? JSON.stringify(body) : undefined,
      signal: controller.signal,
    });
  } catch (err) {
    if (controller.signal.aborted) {
      const cancelled = signal?.aborted;
      throw new ApiError(0, cancelled ? 'Đã hủy câu hỏi.' : 'Hệ thống phản hồi quá lâu, bạn thử lại nhé.');
    }
    throw new ApiError(0, 'Không kết nối được máy chủ.', err);
  } finally {
    clearTimeout(timer);
  }

  const data = await response.json().catch(() => null);
  if (response.status === 401 && path !== '/auth/login') {
    setToken(null);
    window.dispatchEvent(new CustomEvent('hsa:session-expired'));
  }
  if (!response.ok) {
    const message = data?.message || data?.detail || `Lỗi máy chủ (${response.status}).`;
    throw new ApiError(response.status, typeof message === 'string' ? message : 'Yêu cầu không hợp lệ.', data);
  }
  return data;
}
