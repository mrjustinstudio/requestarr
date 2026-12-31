import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from './api.js';
import { onceShown } from './searching.js';
import { N, labels } from './i18n.js';

// Search as you type: results start at 2 letters, about 300 ms after typing
// pauses. With no filter picked, every kind is searched at once and each row
// fills in as its source answers. Filters (chips) can be picked before or
// after typing; picking one after a search only narrows what is already
// there. Each kind's answer for the same words is kept for the session (5
// minutes), and a search still running for older words is stopped, so only
// the newest words' answers ever show.

export const KINDS = ['movie', 'tv', 'book', 'game', 'comic', 'music', 'manga', 'magazine', 'podcast', 'person'];
export const KIND_NAMES = labels({ movie: N('Movies'), tv: N('TV'), book: N('Books'), game: N('Games'), comic: N('Comics'), music: N('Music'), manga: N('Manga'), magazine: N('Magazines'), podcast: N('Podcasts'), person: N('People') });
export const MIN_CHARS = 2;
export const DEBOUNCE_MS = 300;
export const CACHE_MS = 5 * 60 * 1000;

export const tidy = (words) => (words || '').trim().replace(/\s+/g, ' ');
const same = (words) => tidy(words).toLowerCase();

// The kinds a choice of filters searches: all of them (all that are set
// up here) when none is picked.
export const kindsFor = (chips, all = KINDS) => (chips.length ? all.filter((k) => chips.includes(k)) : all);

// What recent searches call a search with these filters.
export const recentKind = (chips) => (chips.length === 1 ? chips[0] : 'all');

export const keyFor = (kind, words, platform = '') =>
  JSON.stringify([kind, same(words), kind === 'game' ? platform || '' : '']);

// The server's address for one kind. `keep`: the server keeps it in recent
// searches (an explicit search of one kind); search as you type never does.
export function searchPath(kind, words, platform = '', { keep = false } = {}) {
  let path = `/search?kind=${kind}&q=${encodeURIComponent(tidy(words))}`;
  if (kind === 'game' && platform) path += `&platform=${encodeURIComponent(platform)}`;
  return keep ? path : `${path}&keep=false`;
}

// Answers kept for a while, by keyFor.
export class SearchCache {
  constructor(ms = CACHE_MS, now = () => Date.now()) {
    this.ms = ms;
    this.now = now;
    this.rows = new Map();
  }

  get(key) {
    const hit = this.rows.get(key);
    if (!hit) return undefined;
    if (this.now() - hit.at >= this.ms) {
      this.rows.delete(key);
      return undefined;
    }
    return hit.results;
  }

  set(key, results) {
    this.rows.set(key, { at: this.now(), results });
    if (this.rows.size > 300) this.rows.delete(this.rows.keys().next().value);
  }

  clear() {
    this.rows.clear();
  }
}

// The one the website keeps while it's open.
export const sessionCache = new SearchCache();

// A magazine's "ask for it by this name" card fits any words typed, so it
// shows only when Magazines is the one kind searched, not among many.
export function askOnlyAlone(row, many) {
  if (!many || row.kind !== 'magazine' || !row.results) return row;
  return { ...row, results: row.results.filter((item) => !item.ask) };
}

// A kind that isn't set up here (no Arcadarr, no TMDB or ComicVine key)
// says so; with every kind searched, that row just doesn't show.
export const notSetUp = (row) =>
  row.status === 'error' &&
  (row.code === 409 || (row.code === 503 && /can't be requested yet|needs a ComicVine API key/.test(row.error || '')));

// `onSettle(words, chips)`: told each time a search for new words starts.
// `kinds`: what can be searched here (kinds whose app is set up).
export function useLiveSearch({ call = api, cache = sessionCache, delay = DEBOUNCE_MS, onSettle, kinds = KINDS } = {}) {
  const [q, setQ] = useState('');
  const [chips, setChipsNow] = useState([]);
  const [platform, setPlatformNow] = useState('');
  const [settled, setSettled] = useState(''); // the words the rows are for
  const [entries, setEntries] = useState({}); // keyFor -> { status, results, error, code }
  const known = useRef({}); // the same, for the callbacks
  const timer = useRef(null);
  const flights = useRef(new Map()); // keyFor -> { stop, words }
  const latest = useRef({ chips: [], platform: '' }); // for the typing timer
  const told = useRef(onSettle);
  const allowed = useRef(kinds);
  useEffect(() => {
    told.current = onSettle;
    allowed.current = kinds;
  });
  const forChips = useCallback((ch) => kindsFor(ch, allowed.current), []);

  const put = useCallback((key, entry) => {
    known.current[key] = entry;
    setEntries((e) => ({ ...e, [key]: entry }));
  }, []);

  // One kind's answer: from the cache, or asked for (`fresh`: asked again,
  // keeping what shows until the answer comes). A kind that failed for these
  // words is asked again only for new words or on Enter (`retry`), not
  // because a filter changed.
  const fetchKind = useCallback((kind, words, plat, { fresh = false, keep = false, retry = true } = {}) => {
    const key = keyFor(kind, words, plat);
    if (!fresh) {
      if (flights.current.has(key)) return;
      if (!retry && known.current[key]?.status === 'error') return;
      const hit = cache.get(key);
      if (hit) {
        put(key, { status: 'done', results: hit });
        if (keep) call('/searches', { method: 'POST', body: { kind, q: tidy(words), platform: plat || null, found: hit.length } }).catch(() => {});
        return;
      }
    }
    flights.current.get(key)?.stop.abort();
    const stop = new AbortController();
    flights.current.set(key, { stop, words: same(words) });
    const began = Date.now();
    put(key, { status: 'loading', results: fresh ? known.current[key]?.results : undefined });
    const show = (entry) => onceShown(fresh ? 0 : began, () => {
      if (!stop.signal.aborted) put(key, entry);
    });
    call(searchPath(kind, words, plat, { keep }), { signal: stop.signal })
      .then(
        (results) => {
          cache.set(key, results);
          show({ status: 'done', results });
        },
        (err) => {
          // Asked again after a request: what showed stays if that fails.
          const before = fresh && known.current[key]?.results;
          show(before ? { status: 'done', results: before } : { status: 'error', error: err.message, code: err.status });
        },
      )
      .finally(() => {
        if (flights.current.get(key)?.stop === stop) flights.current.delete(key);
      });
  }, [call, cache, put]);

  // Search these words in every kind the filters cover; stop what's running
  // for any other words.
  const run = useCallback((words, ch, plat, opts) => {
    for (const [key, f] of flights.current) {
      if (f.words !== same(words)) {
        f.stop.abort();
        flights.current.delete(key);
      }
    }
    setSettled(tidy(words));
    told.current?.(tidy(words), ch);
    for (const kind of forChips(ch)) fetchKind(kind, words, plat, opts);
  }, [fetchKind, forChips]);

  const type = useCallback((next) => {
    setQ(next);
    clearTimeout(timer.current);
    if (tidy(next).length < MIN_CHARS) {
      for (const f of flights.current.values()) f.stop.abort();
      flights.current.clear();
      setSettled('');
      return;
    }
    timer.current = setTimeout(() => run(next, latest.current.chips, latest.current.platform), delay);
  }, [delay, run]);

  // Enter, Search or a recent search: now, without waiting for the pause.
  const searchNow = useCallback((words = q, { ch = latest.current.chips, plat = latest.current.platform, keep = false } = {}) => {
    clearTimeout(timer.current);
    setQ(words);
    latest.current = { chips: ch, platform: plat };
    setChipsNow(ch);
    setPlatformNow(plat);
    if (tidy(words).length < MIN_CHARS) return;
    run(words, ch, plat, { keep });
  }, [q, run]);

  // Filters: what's already found is narrowed at once; a kind not asked yet
  // for these words is asked now.
  const setChips = useCallback((next) => {
    latest.current = { ...latest.current, chips: next };
    setChipsNow(next);
    if (settled && tidy(q).length >= MIN_CHARS) {
      for (const kind of forChips(next)) fetchKind(kind, settled, latest.current.platform, { retry: false });
    }
  }, [fetchKind, forChips, q, settled]);

  // `quiet`: only forget it (the TV, whose platform only comes from a recent
  // search, when other words are typed).
  const setPlatform = useCallback((next, { quiet = false } = {}) => {
    latest.current = { ...latest.current, platform: next };
    setPlatformNow(next);
    if (!quiet && settled && forChips(latest.current.chips).includes('game')) fetchKind('game', settled, next);
  }, [fetchKind, forChips, settled]);

  // One kind again, after asking for something in it.
  const refresh = useCallback((kind) => {
    if (settled) fetchKind(kind, settled, platform, { fresh: true });
  }, [fetchKind, platform, settled]);

  useEffect(() => () => {
    clearTimeout(timer.current);
    for (const f of flights.current.values()) f.stop.abort();
  }, []);

  const live = settled && tidy(q).length >= MIN_CHARS;
  const picked = kindsFor(chips, kinds);
  const rows = live
    ? picked.map((kind) => askOnlyAlone({ kind, ...(entries[keyFor(kind, settled, platform)] || { status: 'loading' }) }, picked.length > 1))
    : [];
  const waiting = tidy(q).length >= MIN_CHARS && same(q) !== same(settled);
  const loading = rows.some((r) => r.status === 'loading');
  const done = live && !loading && !waiting;
  const found = rows.reduce((n, r) => n + (r.status === 'done' ? r.results.length : 0), 0);

  return { q, chips, platform, settled: live ? settled : '', rows, waiting, loading, done, found, type, searchNow, setChips, setPlatform, refresh };
}
