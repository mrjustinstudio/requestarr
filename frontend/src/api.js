// Small wrapper around fetch for Requestarr's own API. Errors carry the
// server's plain-language message so pages can show it as is.

import { withBase } from './base.js';
import { currentLanguage, t } from './i18n.js';

export class ApiError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

// `file` sends a file as the body as it is (a picture upload), instead of
// JSON.
export async function api(path, { method = 'GET', body, file, signal } = {}) {
  // The server answers (errors, labels) in the language the website shows.
  const init = { method, credentials: 'same-origin', headers: { 'Accept-Language': currentLanguage() } };
  if (signal) init.signal = signal;
  if (file !== undefined) {
    init.headers['Content-Type'] = file.type || 'application/octet-stream';
    init.body = file;
  } else if (body !== undefined) {
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(body);
  }
  let res;
  try {
    res = await fetch(withBase(`/api${path}`), init);
  } catch (err) {
    if (err?.name === 'AbortError') throw err;
    throw new ApiError(0, t("Can't reach Requestarr right now. Check your connection, or try again in a minute."));
  }
  if (res.status === 204) return null;
  let data;
  try {
    data = await res.json();
  } catch {
    data = null;
  }
  if (!res.ok) {
    const detail = data && data.detail;
    let message;
    if (typeof detail === 'string') message = detail;
    else if (Array.isArray(detail)) message = t('Please check what you typed.');
    // A proxy's answer while the server restarts.
    else if ([502, 503, 504].includes(res.status)) message = t("Requestarr isn't answering right now (it may be restarting). Try again in a minute.");
    else message = t('Something went wrong ({status}).', { status: res.status });
    throw new ApiError(res.status, message);
  }
  return data;
}
