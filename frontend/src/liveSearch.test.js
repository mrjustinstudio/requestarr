import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, renderHook } from '@testing-library/react';
import { KINDS, SearchCache, askOnlyAlone, keyFor, kindsFor, notSetUp, recentKind, searchPath, tidy, useLiveSearch } from './liveSearch.js';
import { recentLine } from './recent.js';

// A server that answers only when told to, and notices being stopped.
function fakeServer() {
  const asked = [];
  const call = vi.fn((path, init = {}) => new Promise((resolve, reject) => {
    const one = { path, init, resolve, reject, stopped: false };
    asked.push(one);
    init.signal?.addEventListener('abort', () => {
      one.stopped = true;
      reject(Object.assign(new Error('stopped'), { name: 'AbortError' }));
    });
  }));
  const open = () => asked.filter((a) => !a.stopped);
  const answer = (pathPart, results) => {
    for (const a of asked.filter((x) => x.path.includes(pathPart) && !x.stopped)) a.resolve(results);
  };
  return { call, asked, open, answer };
}

const kindsAsked = (asked) => asked.map((a) => new URLSearchParams(a.path.split('?')[1]).get('kind'));

describe('search as you type', () => {
  let server;
  let cache;
  const start = (opts = {}) => renderHook(() => useLiveSearch({ call: server.call, cache, ...opts }));

  beforeEach(() => {
    vi.useFakeTimers();
    server = fakeServer();
    cache = new SearchCache();
  });
  afterEach(() => vi.useRealTimers());

  it('waits for typing to pause, from 2 letters, and searches every kind', async () => {
    const { result } = start();
    act(() => result.current.type('d'));
    act(() => { vi.advanceTimersByTime(1000); });
    expect(server.call).not.toHaveBeenCalled(); // one letter: nothing
    act(() => result.current.type('du'));
    act(() => { vi.advanceTimersByTime(200); });
    act(() => result.current.type('dun'));
    act(() => { vi.advanceTimersByTime(200); });
    act(() => result.current.type('dune'));
    expect(result.current.waiting).toBe(true); // shows it's working at once
    expect(server.call).not.toHaveBeenCalled();
    act(() => { vi.advanceTimersByTime(299); });
    expect(server.call).not.toHaveBeenCalled();
    act(() => { vi.advanceTimersByTime(1); });
    // Only the words typing paused on, once per kind, never kept as a recent search.
    expect(kindsAsked(server.asked)).toEqual(KINDS);
    expect(server.asked.every((a) => a.path.includes('q=dune&') && a.path.endsWith('&keep=false'))).toBe(true);
    expect(result.current.rows.map((r) => r.status)).toEqual(KINDS.map(() => 'loading'));
  });

  it('stops the search for older words, so only the newest answers show', async () => {
    const { result } = start();
    act(() => result.current.type('du'));
    act(() => { vi.advanceTimersByTime(300); });
    expect(server.open()).toHaveLength(KINDS.length);
    act(() => result.current.type('dune'));
    act(() => { vi.advanceTimersByTime(300); });
    // The ones for "du" were stopped; one per kind for "dune" runs.
    expect(server.asked.filter((a) => a.path.includes('q=du&')).every((a) => a.stopped)).toBe(true);
    expect(server.open().map((a) => a.path.includes('q=dune&'))).toEqual(KINDS.map(() => true));
    await act(async () => { server.answer('q=dune&', [{ title: 'Dune' }]); });
    await act(async () => { vi.advanceTimersByTime(400); });
    expect(result.current.settled).toBe('dune');
    expect(result.current.rows.every((r) => r.status === 'done' && r.results[0].title === 'Dune')).toBe(true);
    expect(result.current.found).toBe(KINDS.length);
    expect(result.current.done).toBe(true);
    // Back under 2 letters: everything stops and nothing shows.
    act(() => result.current.type('d'));
    expect(result.current.rows).toEqual([]);
  });

  it('fills in each row as its source answers, and keeps a failure to its row', async () => {
    const { result } = start();
    act(() => result.current.type('dune'));
    act(() => { vi.advanceTimersByTime(300); });
    await act(async () => { server.answer('kind=movie', [{ title: 'Dune' }]); });
    await act(async () => { vi.advanceTimersByTime(400); });
    const row = (k) => result.current.rows.find((r) => r.kind === k);
    expect(row('movie').status).toBe('done');
    expect(row('tv').status).toBe('loading');
    expect(result.current.loading).toBe(true);
    const games = server.asked.find((a) => a.path.includes('kind=game'));
    await act(async () => { games.reject(Object.assign(new Error("Arcadarr isn't answering."), { status: 502 })); });
    expect(row('game')).toMatchObject({ status: 'error', error: "Arcadarr isn't answering.", code: 502 });
    expect(row('tv').status).toBe('loading');
  });

  it('filters what is there without searching again, and asks only for kinds not asked yet', async () => {
    const { result } = start();
    act(() => result.current.setChips(['movie'])); // before typing
    act(() => result.current.type('dune'));
    act(() => { vi.advanceTimersByTime(300); });
    expect(kindsAsked(server.asked)).toEqual(['movie']);
    await act(async () => { server.answer('kind=movie', [{ title: 'Dune' }]); });
    await act(async () => { vi.advanceTimersByTime(400); });
    // TV added after: only TV is asked for.
    act(() => result.current.setChips(['movie', 'tv']));
    expect(kindsAsked(server.asked)).toEqual(['movie', 'tv']);
    await act(async () => { server.answer('kind=tv', [{ title: 'Dune: Prophecy' }]); });
    await act(async () => { vi.advanceTimersByTime(400); });
    // Narrowed again, then back: no more searches.
    act(() => result.current.setChips(['tv']));
    expect(result.current.rows.map((r) => r.kind)).toEqual(['tv']);
    act(() => result.current.setChips(['movie', 'tv']));
    expect(result.current.rows.map((r) => [r.kind, r.status])).toEqual([['movie', 'done'], ['tv', 'done']]);
    expect(server.asked).toHaveLength(2);
  });

  it('asks a failed kind again for new words or on Enter, not when a filter changes', async () => {
    const { result } = start();
    act(() => result.current.setChips(['comic']));
    act(() => result.current.type('saga'));
    act(() => { vi.advanceTimersByTime(300); });
    await act(async () => { server.asked[0].reject(Object.assign(new Error("Bindarr isn't answering."), { status: 502 })); });
    await act(async () => { vi.advanceTimersByTime(400); });
    act(() => result.current.setChips([]));
    act(() => result.current.setChips(['comic']));
    expect(kindsAsked(server.asked).filter((k) => k === 'comic')).toHaveLength(1);
    expect(result.current.rows[0]).toMatchObject({ kind: 'comic', status: 'error' });
    act(() => result.current.searchNow('saga'));
    expect(kindsAsked(server.asked).filter((k) => k === 'comic')).toHaveLength(2);
  });

  it('keeps answers for the session, and asks again once they are old', async () => {
    let now = 0;
    cache = new SearchCache(5 * 60 * 1000, () => now);
    const { result } = start();
    act(() => result.current.setChips(['movie']));
    act(() => result.current.type('dune'));
    act(() => { vi.advanceTimersByTime(300); });
    await act(async () => { server.answer('kind=movie', [{ title: 'Dune' }]); });
    await act(async () => { vi.advanceTimersByTime(400); });
    act(() => result.current.type('dun'));
    act(() => { vi.advanceTimersByTime(300); });
    act(() => result.current.type('  DUNE '));
    act(() => { vi.advanceTimersByTime(300); });
    // "dune" again (any case or spacing): from memory, at once.
    expect(result.current.rows[0]).toMatchObject({ status: 'done', results: [{ title: 'Dune' }] });
    expect(server.asked.filter((a) => a.path.includes('q=dune'))).toHaveLength(1);
    now = 5 * 60 * 1000;
    act(() => result.current.type('dune'));
    act(() => result.current.searchNow('dune'));
    expect(server.asked.filter((a) => a.path.includes('q=dune'))).toHaveLength(2);
  });

  it('searches at once on Enter, and tells who wants to know', async () => {
    const onSettle = vi.fn();
    const { result } = start({ onSettle });
    act(() => result.current.setChips(['book']));
    act(() => result.current.type('hyperion'));
    act(() => result.current.searchNow('hyperion', { keep: true }));
    // Kept as a recent search by the server: an explicit search of one kind.
    expect(server.asked.map((a) => a.path)).toEqual(['/search?kind=book&q=hyperion']);
    expect(onSettle).toHaveBeenCalledWith('hyperion', ['book']);
    act(() => { vi.advanceTimersByTime(1000); });
    expect(server.asked).toHaveLength(1); // the pause doesn't search again
  });

  it('asks a kind again after a request, keeping what shows', async () => {
    const { result } = start();
    act(() => result.current.setChips(['movie']));
    act(() => result.current.type('dune'));
    act(() => { vi.advanceTimersByTime(300); });
    await act(async () => { server.answer('kind=movie', [{ title: 'Dune', state: 'none' }]); });
    await act(async () => { vi.advanceTimersByTime(400); });
    act(() => result.current.refresh('movie'));
    expect(result.current.rows[0]).toMatchObject({ status: 'loading', results: [{ title: 'Dune', state: 'none' }] });
    await act(async () => { server.answer('kind=movie', [{ title: 'Dune', state: 'requested' }]); });
    expect(result.current.rows[0]).toMatchObject({ status: 'done', results: [{ title: 'Dune', state: 'requested' }] });
  });
});

describe('search words and filters', () => {
  it('names searches, filters and cache keys', () => {
    expect(tidy('  dune   part  two ')).toBe('dune part two');
    expect(kindsFor([])).toEqual(KINDS);
    expect(kindsFor(['tv', 'movie'])).toEqual(['movie', 'tv']); // always in the same order
    expect(recentKind([])).toBe('all');
    expect(recentKind(['book'])).toBe('book');
    expect(recentKind(['book', 'tv'])).toBe('all');
    expect(recentLine({ kind: 'all', words: 'dune', found: 3, at: new Date().toISOString() })).toBe('All · 3 found, just now');
    expect(keyFor('movie', ' Dune ')).toBe(keyFor('movie', 'dune'));
    expect(keyFor('movie', 'dune', 'n64')).toBe(keyFor('movie', 'dune')); // platforms are for games
    expect(keyFor('game', 'mario', 'n64')).not.toBe(keyFor('game', 'mario'));
    expect(searchPath('movie', 'the  matrix')).toBe('/search?kind=movie&q=the%20matrix&keep=false');
    expect(searchPath('game', 'mario', 'n64', { keep: true })).toBe('/search?kind=game&q=mario&platform=n64');
  });

  it("shows a magazine's ask-by-name card only when Magazines is the one kind searched", () => {
    const row = { kind: 'magazine', status: 'done', results: [{ title: 'Dune Monthly', ask: false }, { title: 'dune', ask: true }] };
    expect(askOnlyAlone(row, true).results.map((r) => r.title)).toEqual(['Dune Monthly']);
    expect(askOnlyAlone(row, false)).toBe(row);
    const comic = { kind: 'comic', status: 'done', results: [{ title: 'Dune', ask: true }] };
    expect(askOnlyAlone(comic, true)).toBe(comic);
    expect(askOnlyAlone({ kind: 'magazine', status: 'loading' }, true)).toEqual({ kind: 'magazine', status: 'loading' });
  });

  it('forgets old answers', () => {
    let now = 0;
    const cache = new SearchCache(1000, () => now);
    cache.set('a', [1]);
    now = 999;
    expect(cache.get('a')).toEqual([1]);
    now = 1000;
    expect(cache.get('a')).toBeUndefined();
  });

  it('knows a kind that is not set up from one that failed', () => {
    const err = (code, error) => ({ status: 'error', code, error });
    expect(notSetUp(err(409, 'Searching for people needs a TMDB key.'))).toBe(true);
    expect(notSetUp(err(503, "Games can't be requested yet: an admin connects Arcadarr on the Settings page."))).toBe(true);
    expect(notSetUp(err(503, 'Bindarr needs a ComicVine API key (Settings > Connections) for comics.'))).toBe(true);
    expect(notSetUp(err(502, "Radarr isn't answering."))).toBe(false);
    expect(notSetUp(err(503, "Requestarr isn't answering right now."))).toBe(false);
    expect(notSetUp({ status: 'done', results: [] })).toBe(false);
  });
});
