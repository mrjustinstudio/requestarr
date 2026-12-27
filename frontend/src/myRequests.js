// My requests' filter and sort. The server does the work, so they cover
// every request, not only the first page. The choice is kept on this browser.
export const SHOW = [
  ['all', 'All'],
  ['waiting', 'Waiting'],
  ['on_way', 'On its way'],
  ['ready', 'Ready'],
  ['declined', 'Declined'],
];
export const SORT = [
  ['new', 'Newest first'],
  ['old', 'Oldest first'],
  ['title', 'Title A–Z'],
];
export const KIND_NAMES = { movie: 'Movies', tv: 'TV', book: 'Books', comic: 'Comics', game: 'Games' };
const VIEW_KEY = 'requestarr.myRequests';

export function savedView() {
  try {
    const v = JSON.parse(window.localStorage.getItem(VIEW_KEY)) || {};
    return {
      show: SHOW.some(([k]) => k === v.show) ? v.show : 'all',
      kind: Object.hasOwn(KIND_NAMES, v.kind) ? v.kind : '',
      sort: SORT.some(([k]) => k === v.sort) ? v.sort : 'new',
    };
  } catch {
    return { show: 'all', kind: '', sort: 'new' };
  }
}

export function saveView(view) {
  try {
    window.localStorage.setItem(VIEW_KEY, JSON.stringify(view));
  } catch {
    // Private browsing: the choice just isn't kept.
  }
}

export function minePath(view, offset = 0) {
  const kind = view.kind ? `&kind=${view.kind}` : '';
  const from = offset ? `&offset=${offset}` : '';
  return `/requests/mine?show=${view.show}&sort=${view.sort}${kind}${from}`;
}

// "12 of 340 requests" when filtered, "340 requests" when not.
export function countLine(page, filtered) {
  const all = `${page.all} request${page.all === 1 ? '' : 's'}`;
  return filtered ? `${page.total} of ${all}` : all;
}
