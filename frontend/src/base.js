// The URL base Requestarr is served under (REQUESTARR_URL_BASE), like
// "/requestarr", or "" at the root. The server writes it into index.html,
// since the page allows no inline script.
export function readBase(doc = document) {
  const value = doc.querySelector('meta[name="requestarr-base"]')?.getAttribute('content') || '';
  return value.replace(/\/+$/, '');
}

export const BASE = readBase();

// A path on this server ("/privacy", "/api/..."), under the base.
export const withBase = (path) => `${BASE}${path}`;
