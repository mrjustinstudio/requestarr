// Books: the Ebook / Audiobook / Both choice, and the words for where a book
// stands in the formats picked.

export const FORMAT_CHOICES = [
  ['ebook', 'Ebook'],
  ['audiobook', 'Audiobook'],
  ['both', 'Both'],
];
export const FORMAT_LABEL = { ebook: 'Ebook', audiobook: 'Audiobook' };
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
  if (fresh.length === 0) return 'Notify me';
  return fresh.length === 2 ? 'Request both' : `Request ${FORMAT_LABEL[fresh[0]].toLowerCase()}`;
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

export const STANDING_WORD = {
  available: 'On the server',
  downloading: 'Downloading',
  requested: 'Requested',
};

// "Book 2 of Mistborn", "Mistborn", or null.
export function seriesLine(book) {
  if (!book.series) return null;
  const n = book.series_position;
  if (n === null || n === undefined) return book.series;
  return `Book ${Number.isInteger(n) ? n : n.toFixed(1).replace(/\.0$/, '')} of ${book.series}`;
}

export function formatWords(formats) {
  return formats.length === 2 ? 'ebooks and audiobooks' : formats[0] === 'audiobook' ? 'audiobooks' : 'ebooks';
}

// What to say after asking for many books at once.
export function bulkNotice(out) {
  const reqs = out.requests || [];
  const parts = [];
  if (reqs.length) {
    const n = reqs.length === 1 ? reqs[0].title : `${reqs.length} books`;
    if (reqs.every((r) => r.status === 'approved')) parts.push(`${n} requested and on the way.`);
    else if (reqs.some((r) => r.status === 'failed')) parts.push(`${n} requested, but some couldn't be sent on yet.`);
    else parts.push(`${n} requested. They wait for approval.`);
  }
  if (out.joined) parts.push(`You're on the list for ${out.joined === 1 ? '1 book' : `${out.joined} books`} someone else asked for.`);
  if (out.skipped && out.skipped.length) {
    parts.push(`${out.skipped.length === 1 ? '1 was' : `${out.skipped.length} were`} already on the server or yours.`);
  }
  if (out.unknown) parts.push(`Bindarr couldn't look up ${out.unknown === 1 ? '1 book' : `${out.unknown} books`}.`);
  return parts.join(' ');
}

const STATE_WORDS = { available: 'On the server', requested: 'Requested', downloading: 'Downloading' };
const LOWER = { available: 'on the server', requested: 'requested', downloading: 'downloading' };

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
    .map((f) => `${FORMAT_LABEL[f.format]} ${LOWER[f.state] || f.state}`)
    .join(' · ');
}

// Changes when a format's state does, so the switch starts over on the new
// states (after a request, say).
export const formatsKey = (item) => item.formats.map((f) => `${f.format}:${f.state}:${f.joinable ? 1 : 0}`).join(',');
