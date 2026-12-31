// My requests' filter and sort. The server does the work, so they cover
// every request, not only the first page. The choice is kept on this browser.
import { N, labels, t, tp } from './i18n.js';

export const SHOW = [
  ['all', N('All')],
  ['waiting', N('Waiting')],
  ['on_way', N('On its way')],
  ['ready', N('Ready')],
  ['declined', N('Declined')],
  ['freed', N('Freed up')],
];
export const SORT = [
  ['new', N('Newest first')],
  ['old', N('Oldest first')],
  ['title', N('Title A–Z')],
];
export const KIND_NAMES = labels({ movie: N('Movies'), tv: N('TV'), book: N('Books'), comic: N('Comics'), game: N('Games'), music: N('Music'), manga: N('Manga'), magazine: N('Magazines'), podcast: N('Podcasts'), youtube: N('YouTube'), subtitles: N('Subtitles') });
const VIEW_KEY = 'requestarr.myRequests';

export function savedView() {
  try {
    const v = JSON.parse(window.localStorage.getItem(VIEW_KEY)) || {};
    return {
      show: SHOW.some(([k]) => k === v.show) ? v.show : 'all',
      kind: Object.hasOwn(KIND_NAMES, v.kind) ? v.kind : '',
      sort: SORT.some(([k]) => k === v.sort) ? v.sort : 'new',
      whose: v.whose === 'everyone' ? 'everyone' : 'mine',
    };
  } catch {
    return { show: 'all', kind: '', sort: 'new', whose: 'mine' };
  }
}

export function saveView(view) {
  try {
    window.localStorage.setItem(VIEW_KEY, JSON.stringify(view));
  } catch {
    // Private browsing: the choice just isn't kept.
  }
}

// Whose: your own, or everyone's (admins, and roles that see everyone's).
export const WHOSE = [
  ['mine', N('Mine')],
  ['everyone', N("Everyone's")],
];

export function minePath(view, offset = 0) {
  const kind = view.kind ? `&kind=${view.kind}` : '';
  const from = offset ? `&offset=${offset}` : '';
  const whose = view.whose === 'everyone' ? '&whose=everyone' : '';
  return `/requests/mine?show=${view.show}&sort=${view.sort}${kind}${whose}${from}`;
}

// "12 of 340 requests" when filtered, "340 requests" when not.
export function countLine(page, filtered) {
  return filtered
    ? tp(page.all, '{total} of {n} request', '{total} of {n} requests', { total: page.total })
    : tp(page.all, '{n} request', '{n} requests');
}

const FORMAT_LABEL = labels({ ebook: N('ebook'), audiobook: N('audiobook') });

// A book request's formats, ['ebook', 'audiobook'], as "ebook and audiobook".
export function formatWords(formats) {
  const names = formats.map((f) => FORMAT_LABEL[f] || f);
  return names.length ? names.reduce((first, last) => t('{first} and {last}', { first, last })) : '';
}
