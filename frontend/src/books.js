// Books: the Ebook / Audiobook / Both choice, and the words for where a book
// stands in the formats picked.
import { N, labels, t, tp } from './i18n.js';

// Shown with t(word).
export const FORMAT_CHOICES = [
  ['ebook', N('Ebook')],
  ['audiobook', N('Audiobook')],
  ['both', N('Both')],
];
export const FORMAT_LABEL = labels({ ebook: N('Ebook'), audiobook: N('Audiobook') });
// A Request button for a pick: shown with t(REQUEST_AS[pick]).
export const REQUEST_AS = { both: N('Request both'), ebook: N('Request ebook'), audiobook: N('Request audiobook') };
const CHOICE_KEY = 'requestarr_book_format';

export function formatsFor(choice) {
  if (choice === 'both') return ['ebook', 'audiobook'];
  return [choice === 'audiobook' ? 'audiobook' : 'ebook'];
}

// The format pick one book starts on: Both, or the one format still open
// when the other is on the server or already asked for.
// The formats a book's Request bar shows as icons: the ones picked, or, when
// nothing can be asked for, the ones on the server or asked for.
export function bookKinds(item, choice) {
  if (item.formats.some((f) => f.state === 'none' || f.joinable)) return formatsFor(choice);
  const here = item.formats.filter((f) => f.state !== 'none').map((f) => f.format);
  return here.length ? here : ['ebook', 'audiobook'];
}

export function startChoice(book) {
  const open = (book.formats || []).filter((f) => f.state === 'none' || f.joinable).map((f) => f.format);
  return open.length === 1 ? open[0] : 'both';
}

// The words on a book's Request button for a pick: "Request both",
// "Request audiobook", or "Notify me" when only someone else's request is left.
export function requestWord(book, choice) {
  const fresh = formatsFor(choice).filter((f) => book.formats.some((x) => x.format === f && x.state === 'none'));
  if (fresh.length === 0) return t('Notify me');
  return t(REQUEST_AS[fresh.length === 2 ? 'both' : fresh[0]]);
}

// The last choice made on this browser, so a listener isn't asked again.
export function savedChoice() {
  try {
    const v = window.localStorage.getItem(CHOICE_KEY);
    return FORMAT_CHOICES.some(([k]) => k === v) ? v : 'ebook';
  } catch {
    return 'ebook';
  }
}

export function saveChoice(choice) {
  try {
    window.localStorage.setItem(CHOICE_KEY, choice);
  } catch {
    // Private browsing: the choice just isn't kept.
  }
}

// Where a book stands in the picked formats: 'available' (all of them on the
// server), 'none' (one can be asked for), 'joinable' (someone else asked),
// 'downloading', or 'requested'.
export function standing(book, formats) {
  const picked = book.formats.filter((f) => formats.includes(f.format));
  if (picked.length === 0) return 'requested';
  if (picked.every((f) => f.state === 'available')) return 'available';
  if (picked.some((f) => f.state === 'none')) return 'none';
  if (picked.some((f) => f.joinable)) return 'joinable';
  if (picked.some((f) => f.state === 'downloading')) return 'downloading';
  return 'requested';
}

export const STANDING_WORD = labels({
  available: N('On the server'),
  downloading: N('Downloading'),
  requested: N('Requested'),
});

// "Book 2 of Mistborn", "Mistborn", or null.
export function seriesLine(book) {
  if (!book.series) return null;
  const n = book.series_position;
  if (n === null || n === undefined) return book.series;
  return t('Book {n} of {series}', { n: Number.isInteger(n) ? n : n.toFixed(1).replace(/\.0$/, ''), series: book.series });
}

export function formatWords(formats) {
  return formats.length === 2 ? t('ebooks and audiobooks') : formats[0] === 'audiobook' ? t('audiobooks') : t('ebooks');
}

// What to say after asking for many books at once.
// ``user``: the name of who they were asked for (Request options), if not you.
export function bulkNotice(out, user = null) {
  const reqs = out.requests || [];
  const parts = [];
  if (reqs.length) {
    const one = reqs.length === 1;
    const title = reqs[0].title;
    if (user && reqs.every((r) => r.status === 'approved')) {
      parts.push(one
        ? t('{title} is requested for {user} and on its way.', { title, user })
        : tp(reqs.length, '{n} book is requested for {user} and on its way.', '{n} books are requested for {user} and on their way.', { user }));
    } else if (reqs.every((r) => r.status === 'approved')) {
      parts.push(one
        ? t('{title} requested and on the way.', { title })
        : tp(reqs.length, '{n} book requested and on the way.', '{n} books requested and on the way.'));
    } else if (reqs.some((r) => r.status === 'failed')) {
      parts.push(one
        ? t("{title} requested, but some couldn't be sent on yet.", { title })
        : tp(reqs.length, "{n} book requested, but some couldn't be sent on yet.", "{n} books requested, but some couldn't be sent on yet."));
    } else {
      parts.push(one
        ? t('{title} requested. They wait for approval.', { title })
        : tp(reqs.length, '{n} book requested. They wait for approval.', '{n} books requested. They wait for approval.'));
    }
  }
  if (out.joined) {
    parts.push(user
      ? tp(out.joined, '{user} is on the list for {n} book someone else asked for.', '{user} is on the list for {n} books someone else asked for.', { user })
      : tp(out.joined, "You're on the list for {n} book someone else asked for.", "You're on the list for {n} books someone else asked for."));
  }
  if (out.skipped && out.skipped.length) {
    parts.push(user
      ? tp(out.skipped.length, '{n} was already on the server or theirs.', '{n} were already on the server or theirs.')
      : tp(out.skipped.length, '{n} was already on the server or yours.', '{n} were already on the server or yours.'));
  }
  if (out.unknown) parts.push(tp(out.unknown, "Bindarr couldn't look up {n} book.", "Bindarr couldn't look up {n} books."));
  return parts.join(' ');
}

const STATE_WORDS = labels({ available: N('On the server'), requested: N('Requested'), downloading: N('Downloading') });
// "Ebook on the server": shown with t(FORMAT_IS[state], { format }).
const FORMAT_IS = { available: N('{format} on the server'), requested: N('{format} requested'), downloading: N('{format} downloading') };

// What's here already: "On the server" when both formats are, "Ebook on the
// server" or "Ebook on the server · Audiobook requested" when they differ,
// nothing when neither is here or asked for.
export function formatsLine(book) {
  const states = new Set(book.formats.map((f) => f.state));
  if (states.size === 1) {
    const [only] = states;
    return STATE_WORDS[only] || null;
  }
  return book.formats
    .filter((f) => f.state !== 'none')
    .map((f) => (FORMAT_IS[f.state] ? t(FORMAT_IS[f.state], { format: FORMAT_LABEL[f.format] }) : `${FORMAT_LABEL[f.format]} ${f.state}`))
    .join(' · ');
}

// Changes when a format's state does, so the switch starts over on the new
// states (after a request, say).
export const formatsKey = (item) => item.formats.map((f) => `${f.format}:${f.state}:${f.joinable ? 1 : 0}`).join(',');
