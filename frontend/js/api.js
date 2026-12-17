// Accesso alle API del backend: cookie di sessione HttpOnly + header X-CSRF-Token.

let csrfToken = null;
let currentUserId = null;
const listeners = { unauthorized: [], passwordRequired: [] };

export function setCsrf(token, userId) { csrfToken = token || null; currentUserId = userId == null ? null : userId; }

// Token CSRF non più valido (es. nuovo accesso da un'altra scheda, che sostituisce la sessione):
// se il cookie appartiene ancora allo stesso utente si riprende il token nuovo e si ripete la richiesta.
async function refreshCsrf() {
  try {
    const res = await fetch('/api/auth/me', { credentials: 'same-origin', cache: 'no-store', headers: { Accept: 'application/json' } });
    if (!res.ok) return false;
    const data = await res.json();
    if (currentUserId != null && data.user.id !== currentUserId) return false;
    csrfToken = data.csrf_token;
    return true;
  } catch (e) { return false; }
}
export function on(event, fn) { listeners[event].push(fn); }

export class ApiError extends Error {
  constructor(status, detail) {
    const msg = typeof detail === 'string' ? detail : (detail && detail.message) || 'Errore ' + status;
    super(msg);
    this.status = status;
    this.detail = detail;
    this.errors = (detail && typeof detail === 'object' && detail.errors) || null;
  }
}

export async function api(method, path, body, opts = {}) {
  const headers = { Accept: 'application/json' };
  // un file (Blob) parte così com'è, senza JSON: è il corpo grezzo della richiesta
  const isFile = typeof Blob !== 'undefined' && body instanceof Blob;
  if (body !== undefined) headers['Content-Type'] = isFile ? 'application/octet-stream' : 'application/json';
  if (method !== 'GET' && csrfToken) headers['X-CSRF-Token'] = csrfToken;
  let res;
  try {
    res = await fetch(path, {
      method, headers, credentials: 'same-origin', cache: 'no-store',
      body: body === undefined ? undefined : isFile ? body : JSON.stringify(body),
    });
  } catch (e) {
    throw new ApiError(0, 'Server non raggiungibile: controlla la rete e riprova');
  }
  if (opts.raw && res.ok) return res;
  let data = null;
  const ct = res.headers.get('content-type') || '';
  if (ct.includes('application/json')) {
    try { data = await res.json(); } catch (e) { data = null; }
  }
  if (res.ok) return data;
  const detail = data && data.detail !== undefined ? data.detail : 'Errore ' + res.status;
  if (res.status === 403 && method !== 'GET' && !opts.retried && typeof detail === 'string' && detail.includes('CSRF')) {
    if (await refreshCsrf()) return api(method, path, body, Object.assign({}, opts, { retried: true }));
    const e401 = new ApiError(401, 'Sessione cambiata: accedi di nuovo');
    if (!opts.noAuthEvent) listeners.unauthorized.forEach(fn => fn(e401));
    throw e401;
  }
  const err = new ApiError(res.status, detail);
  if (res.status === 401 && !opts.noAuthEvent) listeners.unauthorized.forEach(fn => fn(err));
  if (res.status === 403 && res.headers.get('X-Password-Change-Required')) listeners.passwordRequired.forEach(fn => fn(err));
  if (res.status === 429) {
    const ra = res.headers.get('Retry-After');
    if (ra) err.retryAfter = +ra;
  }
  throw err;
}

export const get = (p, o) => api('GET', p, undefined, o);
export const post = (p, b, o) => api('POST', p, b === undefined ? {} : b, o);
export const put = (p, b, o) => api('PUT', p, b, o);
export const del = (p, o) => api('DELETE', p, undefined, o);
