import { useEffect, useState } from 'react';
import { api } from './api.js';
import { N, t, tp } from './i18n.js';
import { dateText } from './dates.js';

// Status badges (item 6): where a request really is, the same on the
// website, phone and Apple TV. The server sends each request's and card's
// `badge` ({ stage, percent, left, episode, release, note }); this turns it
// into words, colours and an icon. Every badge has a word and an icon, so it
// never relies on colour, and each colour pair passes WCAG AA.

export const BADGE = {
  pending: { label: N('Pending approval'), bg: '#f59e0b', fg: '#1f1400', icon: 'clock' },
  approved: { label: N('Approved'), bg: '#2563eb', fg: '#ffffff', icon: 'check' },
  unreleased: { label: N('Not released yet'), bg: '#4b5563', fg: '#ffffff', icon: 'cal' },
  searching: { label: N('Searching'), bg: '#7c3aed', fg: '#ffffff', dot: true },
  downloading: { label: N('Downloading'), bg: '#0e7490', fg: '#ffffff', icon: 'down' },
  importing: { label: N('Importing'), bg: '#0f766e', fg: '#ffffff', icon: 'box' },
  // Movies and shows say Available until Requestarr reads the media server;
  // then the server names it ("on") and the badge says On Plex.
  available: { label: N('Available'), bg: '#15803d', fg: '#ffffff', icon: 'play' },
  partial: { label: N('Partly available'), bg: 'rgba(10,14,12,.82)', fg: '#86efac', border: '#22c55e', icon: 'half' },
  declined: { label: N('Declined'), bg: '#dc2626', fg: '#ffffff', icon: 'x' },
  attention: { label: N('Needs attention'), bg: '#c2410c', fg: '#ffffff', icon: 'warn' },
  // An episode that's out, not on the server, and nobody asked for it.
  missing: { label: N('Missing'), bg: '#e4e4e7', fg: '#18181b', icon: 'gap' },
  freed: { label: N('Freed up'), bg: '#3f3f46', fg: '#e4e4e7', icon: 'box' },
};

// Where books, comics, manga, magazines, podcasts and games live once they're in.
const PLACE = {
  book: ['Bookend', 'book'],
  comic: ['Bookend', 'book'],
  manga: ['Bookend', 'book'],
  magazine: ['Bookend', 'book'],
  podcast: ['Bookend', 'play'],
  game: ['Arcadarr', 'pad'],
};

// The badge's look for a kind: words, colours and icon. ``on`` is the media
// server that has it ("Plex"), when the server says so.
export function badgeLook(kind, stage, on = null) {
  const base = BADGE[stage];
  if (!base) return null;
  const place = PLACE[kind] || (on ? [on, base.icon] : null);
  if (place && stage === 'available') return { ...base, label: t('On {place}', { place: place[0] }), icon: place[1] };
  if (place && stage === 'partial') return { ...base, label: t('Partly on {place}', { place: place[0] }) };
  return { ...base, label: t(base.label) };
}

// Stages that won't move by themselves: nothing to follow.
export const SETTLED = new Set(['available', 'declined']);
// Which badge a card shows when more than one request covers it.
const ORDER = ['attention', 'downloading', 'importing', 'searching', 'approved', 'unreleased', 'pending', 'partial'];

// "18 min left", "2 h 5 min left", "3 days left".
export function timeLeft(seconds) {
  if (seconds == null || seconds < 0) return null;
  if (seconds < 60) return t('Less than a minute left');
  const min = Math.round(seconds / 60);
  if (min < 60) return t('{min} min left', { min });
  const h = Math.floor(min / 60);
  if (h < 48) return min % 60 ? t('{h} h {min} min left', { h, min: min % 60 }) : t('{h} h left', { h });
  const days = Math.round(h / 24);
  return tp(days, '{n} day left', '{n} days left');
}

// "Out Mar 14" (with the year when it isn't this year).
export function outOn(release, now = new Date()) {
  if (!release) return null;
  const [y, m, d] = release.split('-').map(Number);
  const when = new Date(y, m - 1, d);
  if (Number.isNaN(when.getTime())) return null;
  return t('Out {date}', { date: dateText(when, { year: y !== now.getFullYear() }) });
}

// The progress bar's numbers for a download, else null: the percent, and
// "18 min left" or a show's "Ep 4 of 10" on the right.
export function barFor(badge) {
  if (!badge || badge.stage !== 'downloading' || badge.percent == null) return null;
  const right = badge.episode
    ? t('Ep {episode} of {episodes}', { episode: badge.episode[0], episodes: badge.episode[1] })
    : timeLeft(badge.left);
  return { percent: badge.percent, right: right || '' };
}

// The short line a badge adds under a card's own line, if any.
export function badgeNote(badge) {
  if (!badge) return null;
  if (badge.stage === 'unreleased') return outOn(badge.release);
  if (badge.stage === 'downloading' && badge.percent == null && badge.episode) {
    return t('Ep {episode} of {episodes}', { episode: badge.episode[0], episodes: badge.episode[1] });
  }
  return badge.note || null;
}

// The most telling of several badges, else null.
export function pickBadge(badges) {
  const ranked = badges.filter((b) => b && ORDER.includes(b.stage));
  if (ranked.length === 0) return null;
  return ranked.reduce((best, b) => (ORDER.indexOf(b.stage) < ORDER.indexOf(best.stage) ? b : best));
}

// --- following badges while a page is open -------------------------------------------

// The open requests behind what a page shows, for useLive: request rows
// ({ id, badge }) and cards ({ request_ids, badge }). Settled ones are left
// out, so a page with nothing moving asks nothing.
export function liveIds(things) {
  const ids = new Set();
  for (const t of things || []) {
    if (!t || SETTLED.has(t.badge?.stage)) continue;
    if (Array.isArray(t.request_ids)) t.request_ids.forEach((id) => ids.add(id));
    else if (t.id != null && t.badge) ids.add(t.id);
  }
  return [...ids].sort((a, b) => a - b);
}

// A request row's badge and status with what /api/live said since.
export function liveRow(r, live) {
  const now = live && live[r.id];
  if (!now) return r;
  return { ...r, status: now.status, badge: now.badge, play: 'play' in now ? now.play : r.play };
}

// Where a card's title lives: its own link, or one /api/live sent since
// (it just became available).
export function livePlay(item, live) {
  if (item.play) return item.play;
  const ids = item.request_ids || [];
  const found = ids.map((id) => live && live[id] && live[id].play).find(Boolean);
  return found || null;
}

const PLAY_VERB = {
  play: N('Play on {name}'),
  read: N('Read in {name}'),
  listen: N('Listen in {name}'),
  open: N('Open in {name}'),
};

// "Play on Plex", "Read in Bookend", "Listen in Bookend", "Open in Arcadarr".
export function playWords(play) {
  if (!play) return '';
  return t(PLAY_VERB[play.verb] || PLAY_VERB.open, { name: play.name });
}

// The link, if it's one a browser can open safely.
export function playUrl(play) {
  return play && /^https?:\/\//i.test(play.url || '') ? play.url : null;
}

// A card's badge with what /api/live said about the requests behind it.
export function liveCard(item, live) {
  const ids = item.request_ids || [];
  const heard = ids.map((id) => live && live[id]).filter(Boolean);
  if (heard.length === 0) return item.badge;
  const best = pickBadge(heard.map((h) => h.badge));
  if (best) return best;
  if (heard.some((h) => h.badge?.stage === 'available')) return { stage: 'available' };
  return item.badge;
}

const sleep = (ms) => new Promise((done) => setTimeout(done, ms));

// Follows the badges of `ids` (from liveIds) on /api/live while the page is
// open. The server answers as soon as something changes, or after `wait`
// seconds; then this asks again. Nothing is asked when `ids` is empty.
// Returns { [id]: { status, badge } }.
export function useLive(ids, { call = api, wait = 25, retryMs = 2000 } = {}) {
  const key = (ids || []).join(',');
  const [heard, setHeard] = useState({});
  useEffect(() => {
    if (!key) return undefined;
    let stop = false;
    const ctl = new AbortController();
    (async () => {
      let since = -1;
      let pause = retryMs;
      while (!stop) {
        try {
          const out = await call(`/live?ids=${key}&since=${since}&wait=${since < 0 ? 0 : wait}`, { signal: ctl.signal });
          if (stop) return;
          if (out.version !== since) setHeard((was) => ({ ...was, ...out.requests }));
          since = out.version;
          pause = retryMs;
        } catch (err) {
          if (stop || err.name === 'AbortError') return;
          // Server away (a restart): try again a little later each time.
          await sleep(pause);
          pause = Math.min(pause * 2, 60000);
        }
      }
    })();
    return () => {
      stop = true;
      ctl.abort();
    };
  }, [key, call, wait, retryMs]);
  return heard;
}

// A request row's badge; rows from before badges get one from their status.
// Without a badge from the server. A request sent on says Approved (on its
// way) until a queue shows it downloading.
const STATUS_STAGE = {
  pending: 'pending',
  approved: 'approved',
  downloading: 'approved',
  declined: 'declined',
  available: 'available',
  failed: 'attention',
  removed: 'attention',
  freed: 'freed',
};
export function badgeOf(r) {
  return r.badge || (STATUS_STAGE[r.status] ? { stage: STATUS_STAGE[r.status] } : null);
}
