import { N, labels, t } from './i18n.js';
import { dateTimeText } from './dates.js';
import { albumPath, artistPath } from './music.js';

export const KINDS = ['movie', 'tv', 'book', 'game', 'comic', 'music', 'manga', 'magazine', 'podcast', 'youtube', 'subtitles'];

// The kinds a page lists: Subtitles only once Bazarr is connected (``ready``
// is useReadyKinds()). Saving still sends every kind, so nothing is lost.
export const kindsShown = (ready) => KINDS.filter((k) => k !== 'subtitles' || (ready || []).includes('subtitles'));

export const KIND_LABEL = labels({
  movie: N('Movies'),
  tv: N('TV seasons'),
  book: N('Books'),
  game: N('Games'),
  comic: N('Comics'),
  music: N('Music'),
  manga: N('Manga'),
  magazine: N('Magazines'),
  podcast: N('Podcasts'),
  youtube: N('YouTube channels'),
  subtitles: N('Subtitles'),
});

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
  return dateTimeText(iso);
}

export function describeLimit(row) {
  if (row.limit === null) return t('No limit');
  if (row.limit === 0) return t("Your account can't request these");
  let text =
    row.days === 1
      ? t('{remaining} of {limit} left (every day)', { remaining: row.remaining, limit: row.limit })
      : t('{remaining} of {limit} left (every {days} days)', {
          remaining: row.remaining,
          limit: row.limit,
          days: row.days,
        });
  if (row.remaining === 0 && row.next_free_at) {
    text += ` · ${t('next one {when}', { when: shortDate(row.next_free_at) })}`;
  }
  return text;
}

// What to say after asking for something. ``joined``: someone else had
// asked already, and you were added to their request.
export function requestedNotice(req) {
  const title = req.title;
  if (req.joined) return t("You're on the list for {title}. You'll be told when it's ready.", { title });
  if (req.status === 'approved') return t('{title} is requested and on its way.', { title });
  if (req.status === 'failed') {
    return t('{title} is requested, but sending it on failed: {error}', { title, error: req.error });
  }
  return t('{title} is requested and waits for approval.', { title });
}

// A season or format you can tick: free, or someone else asked for it.
export const canTick = (x) => x.state === 'none' || Boolean(x.joinable);

// Shown with t(JOIN_HINT).
export const JOIN_HINT = N("Ticking one someone already asked for adds you to it, so you're told when it's ready.");

// Where a movie's, show's, book's, comic's, artist's or album's own page is,
// or null (games, manga, magazines, podcasts and YouTube channels have none;
// subtitles open their movie's or show's). Requests keep only a show's TVDB number; its
// page opens from that. A music request is always an album.
export function titlePath(item) {
  if (item.kind === 'subtitles' && item.subtitles) {
    const s = item.subtitles;
    if (s.media === 'movie' && s.tmdb_id) return `/title/movie/${s.tmdb_id}`;
    if (s.media === 'episode' && s.tvdb_id) return `/title/tvdb/${s.tvdb_id}`;
    return null;
  }
  if (item.kind === 'movie' && item.tmdb_id) return `/title/movie/${item.tmdb_id}`;
  if (item.kind === 'tv' && item.tmdb_id) return `/title/tv/${item.tmdb_id}`;
  if (item.kind === 'tv' && item.tvdb_id) return `/title/tvdb/${item.tvdb_id}`;
  if (item.kind === 'book' && item.provider && item.foreign_id) {
    return `/book/${encodeURIComponent(item.provider)}/${encodeURIComponent(item.foreign_id)}`;
  }
  if (item.kind === 'comic') return comicPath(item.target || item.foreign_id);
  if (item.kind === 'music' && item.foreign_id) {
    return item.scope === 'artist' ? artistPath(item.foreign_id) : albumPath(item.foreign_id);
  }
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

// "1964-09-02" as a local date; it lives with the other date helpers.
export { localDate } from './dates.js';
