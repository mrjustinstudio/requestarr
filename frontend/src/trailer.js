const VIDEO_ID = /^[A-Za-z0-9_-]{6,20}$/;

// Whether YouTube's player can show in the trailer pop-up. Requestarr's pages
// keep other sites' content out of their process (Cross-Origin-Embedder-Policy
// "credentialless", main.py). YouTube's player doesn't take part in that, so
// it only loads in a frame marked credentialless. A browser that keeps to the
// policy but has no such mark (Firefox today) offers Play on YouTube instead.
// One that doesn't take the policy (Safari, as far as we know) isn't
// isolated, so any frame loads, as with the policy off (an older server, a
// proxy that drops it).
export function canEmbed(win = window) {
  return !win.crossOriginIsolated || 'credentialless' in win.HTMLIFrameElement.prototype;
}

// YouTube's video id from a trailer address (https://www.youtube.com/watch?v=…).
export function trailerKey(url) {
  if (!url) return null;
  try {
    const id = new URL(url).searchParams.get('v');
    return id && VIDEO_ID.test(id) ? id : null;
  } catch {
    return null;
  }
}
