import { useCallback, useEffect, useState } from 'react';
import { api } from './api.js';
import { N, labels, t, tp } from './i18n.js';
import { dateText } from './dates.js';

// Your recent searches: kept on the server for your profile only, so the
// website, phone and Apple TV show the same ones.

export const KIND_TAB = labels({ all: N('All'), movie: N('Movies'), tv: N('TV'), book: N('Books'), game: N('Games'), comic: N('Comics'), music: N('Music'), manga: N('Manga'), magazine: N('Magazines'), podcast: N('Podcasts'), person: N('People') });

// "10 minutes ago", "earlier today", "yesterday", "3 days ago", "Nov 28".
export function whenWords(iso, now = new Date()) {
  const at = new Date(iso);
  const minutes = Math.floor((now - at) / 60000);
  if (minutes < 1) return t('just now');
  if (minutes < 60) return tp(minutes, '{n} minute ago', '{n} minutes ago');
  const midnight = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate());
  const days = Math.round((midnight(now) - midnight(at)) / 86400000);
  if (days === 0) return t('earlier today');
  if (days === 1) return t('yesterday');
  if (days < 7) return tp(days, '{n} day ago', '{n} days ago');
  return dateText(at, { year: at.getFullYear() !== now.getFullYear() });
}

// "Books · Nothing found, yesterday"
export function recentLine(r, now) {
  const when = whenWords(r.at, now);
  const found = r.found === 0 ? t('Nothing found, {when}', { when }) : t('{n} found, {when}', { n: r.found, when });
  return [KIND_TAB[r.kind], r.platform_name || r.platform, found].filter(Boolean).join(' · ');
}

const DAY = 24 * 60 * 60 * 1000;
const same = (words) => words.trim().replace(/\s+/g, ' ').toLowerCase();

// What to say when this very search found nothing in the last day, or null.
// A game search of every platform answers for each one.
export function emptyBefore(rows, { kind, words, platform = '' }, now = new Date()) {
  const r = (rows || []).find((x) => x.kind === kind && same(x.words) === same(words));
  if (!r || r.found !== 0 || now - new Date(r.at) >= DAY) return null;
  if (r.platform && r.platform !== platform) return null;
  return t('You searched for this {when} and nothing was found.', { when: whenWords(r.at, now) });
}

// The list, read again each time it's about to be shown. Without it (an
// older server, or none there) nothing is said about it.
export function useRecent(showing) {
  const [rows, setRows] = useState([]);
  const load = useCallback(() => api('/searches').then(setRows, () => {}), []);
  useEffect(() => {
    if (showing) load();
  }, [showing, load]);
  const remove = (id) => {
    setRows((all) => all.filter((r) => r.id !== id));
    api(`/searches/${id}`, { method: 'DELETE' }).catch(load);
  };
  const clear = () => {
    setRows([]);
    api('/searches', { method: 'DELETE' }).catch(load);
  };
  return { rows, load, remove, clear };
}
