// Books search can't find: asking for one, and an admin matching it.
import { t } from './i18n.js';

// A request for a book nobody has matched yet: it has no page and can't just
// be approved.
export const needsMatch = (r) => Boolean(r.unlisted && r.unlisted.waiting);

// Where a request stands. A book that isn't listed waits for more than a yes.
export function statusWords(r, labels) {
  if (r.status === 'pending' && needsMatch(r)) return t('Waiting for an admin to find it');
  return labels[r.status] || r.status;
}

// What they typed about it, as [label, words]. Once it's matched, only the
// words they asked with, when the book turned out to be called something else.
export function unlistedLines(r) {
  const u = r.unlisted;
  if (!u || !u.title) return [];
  if (!u.waiting) {
    return u.title === r.title && u.author === r.author ? [] : [[t('Asked for as'), t('{title} by {author}', { title: u.title, author: u.author })]];
  }
  return [[t('Series'), u.series], [t('Link or ISBN'), u.ref], [t('Note'), u.note]].filter(([, words]) => words);
}

// A web address to open, or null for an ISBN or anything else typed there.
export function webLink(words) {
  return /^https?:\/\/[^\s]+$/i.test(words || '') ? words : null;
}

export function askedNotice(req) {
  if (req.joined) return t("Someone already asked for {title}. You'll be told about it too.", { title: req.title });
  return t("{title} is asked for. An admin will look for it, and you'll be told either way.", { title: req.title });
}

// What to send: the optional boxes only when something's in them.
export function askBody({ title, author, series, ref, note, formats }) {
  const body = { title: title.trim(), author: author.trim(), formats };
  for (const [name, words] of Object.entries({ series, ref, note })) if (words.trim()) body[name] = words.trim();
  return body;
}
