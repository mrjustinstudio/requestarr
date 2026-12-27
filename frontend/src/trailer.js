const VIDEO_ID = /^[A-Za-z0-9_-]{6,20}$/;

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
