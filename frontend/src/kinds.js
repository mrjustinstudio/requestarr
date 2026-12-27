export const KINDS = ['movie', 'tv', 'book', 'game', 'comic'];

export const KIND_LABEL = {
  movie: 'Movies',
  tv: 'TV seasons',
  book: 'Books',
  game: 'Games',
  comic: 'Comics',
};

// Number inputs: blank means "no number" (null), anything else a whole number.
export function toLimit(raw) {
  const s = String(raw ?? '').trim();
  if (s === '') return null;
  const n = Number(s);
  return Number.isInteger(n) && n >= 0 ? n : NaN;
}

export function fromLimit(value) {
  return value === null || value === undefined ? '' : String(value);
}

export function shortDate(iso) {
  return new Date(iso).toLocaleString(undefined, {
    weekday: 'short',
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
  });
}

export function describeLimit(row) {
  if (row.limit === null) return 'No limit';
  if (row.limit === 0) return "Your profile can't request these";
  const period = row.days === 1 ? 'day' : `${row.days} days`;
  let text = `${row.remaining} of ${row.limit} left (every ${period})`;
  if (row.remaining === 0 && row.next_free_at) text += ` · next one ${shortDate(row.next_free_at)}`;
  return text;
}

// What to say after asking for something. ``joined``: someone else had
// asked already, and you were added to their request.
export function requestedNotice(req) {
  if (req.joined) return `You're on the list for ${req.title}. You'll be told when it's ready.`;
  if (req.status === 'approved') return `${req.title} is requested and on its way.`;
  if (req.status === 'failed') return `${req.title} is requested, but sending it on failed: ${req.error}`;
  return `${req.title} is requested and waits for approval.`;
}

// A season or format you can tick: free, or someone else asked for it.
export const canTick = (x) => x.state === 'none' || Boolean(x.joinable);

export const JOIN_HINT = "Ticking one someone already asked for adds you to it, so you're told when it's ready.";

// Where a movie's, show's or book's own page is, or null (games have none).
// Requests keep only a show's TVDB number; its page opens from that.
export function titlePath(item) {
  if (item.kind === 'movie' && item.tmdb_id) return `/title/movie/${item.tmdb_id}`;
  if (item.kind === 'tv' && item.tmdb_id) return `/title/tv/${item.tmdb_id}`;
  if (item.kind === 'tv' && item.tvdb_id) return `/title/tvdb/${item.tvdb_id}`;
  if (item.kind === 'book' && item.provider && item.foreign_id) {
    return `/book/${encodeURIComponent(item.provider)}/${encodeURIComponent(item.foreign_id)}`;
  }
  if (item.kind === 'comic') return comicPath(item.target || item.foreign_id);
  return null;
}

// A comic's page from ComicVine's own id: 4050-… a series run, 4045-… a
// story arc, 4000-… an issue.
const COMIC_SCOPE = { 4050: 'run', 4045: 'arc', 4000: 'issue' };

export function comicPath(target) {
  const m = /^(4050|4045|4000)-(\d+)$/.exec(String(target || ''));
  return m ? `/comic/${COMIC_SCOPE[m[1]]}/${m[2]}` : null;
}

// Someone who worked on comics: the runs they worked on, by role.
export function comicPersonPath(id) {
  return `/comic/person/${id}`;
}

// An author's page: every book of theirs, grouped by series.
export function authorPath(name) {
  return `/author?name=${encodeURIComponent(name)}`;
}

// A book series' page, starting on the formats picked.
export function seriesPath(id, choice) {
  return `/series/${id}${choice ? `?as=${choice}` : ''}`;
}

// "1964-09-02" as a local date (new Date() would read it as UTC midnight
// and can show the day before).
export function localDate(iso) {
  const [y, m, d] = String(iso).split('-').map(Number);
  return new Date(y, (m || 1) - 1, d || 1);
}
