/* Fetch wrapper: same-origin cookies, CSRF header, structured API errors. */

export class ApiError extends Error {
  constructor(message, status = 0, payload = null) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.payload = payload;
  }
}

let csrfToken = null;
let unauthorizedHandler = null;

export function setCsrfToken(token) {
  csrfToken = token || null;
}

export function setUnauthorizedHandler(handler) {
  unauthorizedHandler = typeof handler === 'function' ? handler : null;
}

function fallbackMessage(status) {
  if (status === 401) return 'Your session has expired. Please sign in again.';
  if (status === 403) return 'You do not have permission to do that.';
  if (status === 404) return 'That resource could not be found.';
  if (status === 409) return 'That action conflicts with the current state.';
  if (status === 422) return 'Some of the values you entered are invalid.';
  if (status === 429) return 'Too many requests. Please wait a moment and try again.';
  if (status >= 500) return 'The dashboard server had a problem. Please try again.';
  return 'The request could not be completed.';
}

function detailMessage(payload, status) {
  if (payload && typeof payload.detail === 'string' && payload.detail.trim()) {
    return payload.detail;
  }
  if (payload && Array.isArray(payload.detail) && payload.detail.length) {
    const first = payload.detail[0];
    if (first && typeof first.msg === 'string') return first.msg;
  }
  if (payload && Array.isArray(payload.errors) && payload.errors.length) {
    const first = payload.errors[0];
    if (first && typeof first.message === 'string') return first.message;
  }
  return fallbackMessage(status);
}

export async function apiFetch(path, options = {}) {
  const {
    method = 'GET',
    body,
    headers = {},
    skipAuthHandler = false,
    signal,
  } = options;
  const upperMethod = String(method).toUpperCase();
  const requestHeaders = { Accept: 'application/json', ...headers };
  const init = {
    method: upperMethod,
    credentials: 'same-origin',
    headers: requestHeaders,
    cache: 'no-store',
    signal,
  };
  if (body !== undefined) {
    requestHeaders['Content-Type'] = 'application/json';
    init.body = JSON.stringify(body);
  }
  if (upperMethod !== 'GET' && upperMethod !== 'HEAD' && csrfToken) {
    requestHeaders['X-CSRF-Token'] = csrfToken;
  }

  let response;
  try {
    response = await fetch(path, init);
  } catch (error) {
    if (error && error.name === 'AbortError') throw error;
    throw new ApiError(
      'Network error — the dashboard server could not be reached. Check that it is running and try again.',
      0,
    );
  }

  let payload = null;
  const contentType = response.headers.get('content-type') || '';
  if (contentType.includes('application/json')) {
    try {
      payload = await response.json();
    } catch {
      payload = null;
    }
  }

  if (!response.ok) {
    if (response.status === 401 && !skipAuthHandler && unauthorizedHandler) {
      unauthorizedHandler();
    }
    throw new ApiError(detailMessage(payload, response.status), response.status, payload);
  }
  return payload;
}
