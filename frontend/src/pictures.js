// Pictures from other sites (TMDB, MusicBrainz, Bindarr's book sites...)
// come through Requestarr (/api/covers), so the page only loads pictures
// from Requestarr itself (its CSP says img-src 'self') and those sites never
// see who looks at what. Copied from Bindarr's api.js.
import { withBase } from './base.js';

// The address an <img> loads: another site's picture through Requestarr,
// Requestarr's own ("/api/...") under its URL base, and anything else
// (data: pictures, nothing) as it is.
export function imageSrc(url) {
  if (typeof url !== 'string' || !url) return url ?? undefined;
  if (/^https?:\/\//i.test(url)) return withBase(`/api/covers?url=${encodeURIComponent(url)}`);
  if (url.startsWith('//')) return withBase(`/api/covers?url=${encodeURIComponent(`https:${url}`)}`);
  if (url.startsWith('/')) return withBase(url);
  return url;
}

// A picture Requestarr couldn't fetch shows a plain placeholder instead of
// a broken picture. One listener for every page (errors don't bubble, so it
// listens on the way down). The placeholder isn't one of those addresses, so
// it's never swapped again; a picture React reuses with a new address is.
export const COVER_PLACEHOLDER = withBase('/cover-placeholder.svg');
export function coverFallback(root = document) {
  const onError = (e) => {
    const img = e.target;
    if (img instanceof HTMLImageElement && img.src.includes('/api/covers?')) img.src = COVER_PLACEHOLDER;
  };
  root.addEventListener('error', onError, true);
  return () => root.removeEventListener('error', onError, true);
}
