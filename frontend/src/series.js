// Book series: what's missing, where the books stand, and whether asking for
// them fits the person's limit. ``books`` are a series' books as the server
// gives them (place, part, holds, out, and formats as on Search).
import { standing } from './books.js';
import { t, tp } from './i18n.js';

export const MOST_AT_ONCE = 100;
export const bookKey = (b) => `${b.provider}:${b.foreign_id}`;

// Books to ask for: a picked format isn't on the server or asked for, and
// the book is out.
export const missing = (books, formats) => books.filter((b) => b.out && standing(b, formats) === 'none');

export const bookCount = (n) => tp(n, '{n} book', '{n} books');

// Missing books with one of two picked formats here already: "(2 have the
// ebook)", so "missing" doesn't hide them.
function halves(books, formats) {
  if (formats.length < 2) return '';
  const said = formats.map((f) => {
    const n = books.filter((b) => b.formats.some((x) => x.format === f && x.state === 'available')).length;
    if (!n) return null;
    return f === 'audiobook' ? tp(n, '{n} has the audiobook', '{n} have the audiobook') : tp(n, '{n} has the ebook', '{n} have the ebook');
  }).filter(Boolean);
  return said.length ? ` (${said.join(', ')})` : '';
}

// "2 on the server, 5 missing", leaving out what there's none of.
export function standLine(books, formats) {
  const n = { available: 0, downloading: 0, requested: 0, missing: 0, later: 0 };
  for (const b of books) {
    const st = standing(b, formats);
    if (st === 'none') n[b.out ? 'missing' : 'later'] += 1;
    else n[st === 'joinable' ? 'requested' : st] += 1;
  }
  const said = [
    [n.available, tp(n.available, '{n} on the server', '{n} on the server')],
    [n.downloading, tp(n.downloading, '{n} downloading', '{n} downloading')],
    [n.requested, tp(n.requested, '{n} requested', '{n} requested')],
    [n.missing, tp(n.missing, '{n} missing{also}', '{n} missing{also}', { also: halves(missing(books, formats), formats) })],
    [n.later, tp(n.later, '{n} not out yet', '{n} not out yet')],
  ];
  return said.filter(([k]) => k > 0).map(([, words]) => words).join(', ');
}

// What these books count as against the limit: one for every format asked for.
export function unitsOf(books, formats) {
  return books.reduce((n, b) => n + b.formats.filter((f) => formats.includes(f.format) && f.state === 'none').length, 0);
}

// Why these books can't all be asked for now, or null when they can.
export function tooMany(books, formats, limit) {
  if (books.length > MOST_AT_ONCE) return tp(MOST_AT_ONCE, 'You can ask for {n} book at a time.', 'You can ask for {n} books at a time.');
  if (!limit || limit.limit === null || limit.limit === undefined) return null;
  if (limit.limit === 0) return t("Your account isn't set up to request books.");
  const units = unitsOf(books, formats);
  if (units <= limit.remaining) return null;
  const each = formats.length === 2 ? ` ${t('An ebook and its audiobook count as 2.')}` : '';
  if (!limit.remaining) {
    return limit.days === 1
      ? tp(limit.limit, "You've used your {n} book for the last day.", "You've used your {n} books for the last day.")
      : tp(limit.limit, "You've used your {n} book for the last {days} days.", "You've used your {n} books for the last {days} days.", { days: limit.days });
  }
  return tp(units, 'That counts as {n} book, and you can still ask for {remaining}.', 'That counts as {n} books, and you can still ask for {remaining}.', { remaining: limit.remaining }) + each;
}

const number = (n) => (Number.isInteger(n) ? n : n.toFixed(2).replace(/\.?0+$/, ''));

// A book's place in the series: "Book 2", "Books 1-3" for a box set.
export function placeLine(book) {
  if (book.part === 'box') return book.holds ? t('Books {holds}', { holds: book.holds }) : t('Box set');
  return book.place === null || book.place === undefined ? t('Companion book') : t('Book {n}', { n: number(book.place) });
}

// "Book 1 of 7 in Lantern Coast", once the series is known.
export function inSeries(book, series) {
  const n = book.series_position;
  const all = series ? series.books.length : 0;
  if (!Number.isInteger(n) || n < 1 || n > all) return null;
  return t('Book {n} of {all} in {series}', { n, all, series: series.name });
}
