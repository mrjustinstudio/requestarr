import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, renderHook } from '@testing-library/react';
import {
  BADGE, badgeLook, badgeNote, badgeOf, barFor, liveCard, liveIds, livePlay, liveRow, outOn, pickBadge, playUrl,
  playWords, timeLeft, useLive,
} from './badges.js';

// WCAG contrast of two #rrggbb colours.
function contrast(a, b) {
  const lum = (hex) => {
    const [r, g, bl] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255)
      .map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
    return 0.2126 * r + 0.7152 * g + 0.0722 * bl;
  };
  const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

describe('status badges', () => {
  it('has a word and an icon or the dot for every stage, and AA contrast', () => {
    for (const [stage, look] of Object.entries(BADGE)) {
      expect(look.label, stage).toBeTruthy();
      expect(look.icon || look.dot, stage).toBeTruthy();
      // The partly-there badge is see-through dark: its text is measured on near black.
      const bg = look.bg.startsWith('#') ? look.bg : '#0a0e0c';
      expect(contrast(look.fg, bg), stage).toBeGreaterThanOrEqual(4.5);
    }
  });

  it('names where books, comics and games live', () => {
    expect(badgeLook('movie', 'available').label).toBe('Available');
    expect(badgeLook('book', 'available')).toMatchObject({ label: 'On Bookend', icon: 'book' });
    expect(badgeLook('comic', 'partial').label).toBe('Partly on Bookend');
    expect(badgeLook('game', 'available')).toMatchObject({ label: 'On Arcadarr', icon: 'pad' });
    expect(badgeLook('tv', 'partial').label).toBe('Partly available');
    expect(badgeLook('movie', 'nonsense')).toBeNull();
  });

  it('says On Plex when a media server has it', () => {
    expect(badgeLook('movie', 'available', 'Plex')).toMatchObject({ label: 'On Plex', icon: 'play' });
    expect(badgeLook('tv', 'partial', 'Jellyfin').label).toBe('Partly on Jellyfin');
    expect(badgeLook('movie', 'downloading', 'Plex').label).toBe('Downloading');
    expect(badgeLook('movie', 'available', null).label).toBe('Available');
  });

  it('says the time left, the episode and the release day in words', () => {
    expect(timeLeft(1080)).toBe('18 min left');
    expect(timeLeft(30)).toBe('Less than a minute left');
    expect(timeLeft(7500)).toBe('2 h 5 min left');
    expect(timeLeft(3 * 86400)).toBe('3 days left');
    expect(timeLeft(null)).toBeNull();
    expect(barFor({ stage: 'downloading', percent: 62, left: 1080 })).toEqual({ percent: 62, right: '18 min left' });
    expect(barFor({ stage: 'downloading', percent: 35, episode: [4, 10] })).toEqual({ percent: 35, right: 'Ep 4 of 10' });
    expect(barFor({ stage: 'downloading', percent: null })).toBeNull();
    expect(barFor({ stage: 'searching' })).toBeNull();
    const now = new Date(2026, 11, 27);
    expect(outOn('2027-03-14', now)).toMatch(/^Out Mar 14, 2027$/);
    expect(outOn('2026-12-31', now)).toBe('Out Dec 31');
    expect(badgeNote({ stage: 'partial', note: '3 of 10 episodes' })).toBe('3 of 10 episodes');
    expect(badgeNote({ stage: 'searching' })).toBeNull();
  });

  it('picks the most telling badge and follows only what can still move', () => {
    expect(pickBadge([{ stage: 'pending' }, { stage: 'downloading' }]).stage).toBe('downloading');
    expect(pickBadge([{ stage: 'available' }])).toBeNull();
    const rows = [
      { id: 1, badge: { stage: 'downloading' } },
      { id: 2, badge: { stage: 'available' } },
      { id: 3 },
    ];
    expect(liveIds(rows)).toEqual([1]);
    expect(liveIds([{ request_ids: [7, 4], badge: { stage: 'pending' } }, { request_ids: [], badge: null }])).toEqual([4, 7]);
    expect(badgeOf({ status: 'failed' })).toEqual({ stage: 'attention' });
  });

  it('puts what /api/live said on rows and cards', () => {
    const live = { 1: { status: 'available', badge: { stage: 'available' } }, 2: { status: 'downloading', badge: { stage: 'downloading', percent: 5 } } };
    expect(liveRow({ id: 1, status: 'downloading', badge: { stage: 'downloading' } }, live)).toMatchObject({ status: 'available', badge: { stage: 'available' } });
    expect(liveCard({ request_ids: [1, 2], badge: { stage: 'pending' } }, live)).toEqual({ stage: 'downloading', percent: 5 });
    expect(liveCard({ request_ids: [1], badge: { stage: 'downloading' } }, live)).toEqual({ stage: 'available' });
    expect(liveCard({ request_ids: [9], badge: { stage: 'pending' } }, live)).toEqual({ stage: 'pending' });
  });
});

// A server that answers /live when told to, and notices being stopped.
function fakeLive() {
  const asked = [];
  const call = vi.fn((path, init = {}) => new Promise((resolve, reject) => {
    const one = { path, resolve, reject, stopped: false };
    asked.push(one);
    init.signal?.addEventListener('abort', () => {
      one.stopped = true;
      reject(Object.assign(new Error('stopped'), { name: 'AbortError' }));
    });
  }));
  const last = () => asked[asked.length - 1];
  return { call, asked, last };
}

describe('play links', () => {
  const plex = { on: 'plex', name: 'Plex', verb: 'play', url: 'https://app.plex.tv/x' };

  it('says where it opens', () => {
    expect(playWords(plex)).toBe('Play on Plex');
    expect(playWords({ ...plex, name: 'Bookend', verb: 'read' })).toBe('Read in Bookend');
    expect(playWords({ ...plex, name: 'Bookend', verb: 'listen' })).toBe('Listen in Bookend');
    expect(playWords({ ...plex, name: 'Arcadarr', verb: 'open' })).toBe('Open in Arcadarr');
    expect(playWords(null)).toBe('');
  });

  it('only opens web addresses', () => {
    expect(playUrl(plex)).toBe('https://app.plex.tv/x');
    expect(playUrl({ ...plex, url: 'http://10.0.0.5:8096/web/#/details?id=1' })).toMatch(/^http:/);
    expect(playUrl({ ...plex, url: 'javascript:alert(1)' })).toBeNull();
    expect(playUrl({ ...plex, url: undefined })).toBeNull();
    expect(playUrl(null)).toBeNull();
  });

  it('takes the link from /api/live when one comes', () => {
    const row = { id: 7, status: 'downloading', badge: { stage: 'downloading' }, play: null };
    expect(liveRow(row, { 7: { status: 'available', badge: { stage: 'available' }, play: plex } }).play).toBe(plex);
    expect(liveRow({ ...row, play: plex }, { 7: { status: 'available', badge: { stage: 'available' } } }).play).toBe(plex);
    expect(livePlay({ request_ids: [3, 7], play: null }, { 7: { play: plex } })).toBe(plex);
    expect(livePlay({ request_ids: [7], play: plex }, {})).toBe(plex);
    expect(livePlay({ play: null }, null)).toBeNull();
  });
});

describe('useLive', () => {
  let server;
  beforeEach(() => {
    server = fakeLive();
  });
  afterEach(() => vi.useRealTimers());

  it('asks nothing with nothing to follow', () => {
    renderHook(() => useLive([], { call: server.call }));
    expect(server.call).not.toHaveBeenCalled();
  });

  it('asks at once, then waits with the version it has', async () => {
    const { result } = renderHook(() => useLive([3, 5], { call: server.call }));
    expect(server.last().path).toBe('/live?ids=3,5&since=-1&wait=0');
    await act(async () => server.last().resolve({ version: 4, requests: { 3: { status: 'approved', badge: { stage: 'searching' } } } }));
    expect(result.current[3].badge.stage).toBe('searching');
    expect(server.last().path).toBe('/live?ids=3,5&since=4&wait=25');
    await act(async () => server.last().resolve({ version: 6, requests: { 3: { status: 'downloading', badge: { stage: 'downloading', percent: 10 } } } }));
    expect(result.current[3].badge.percent).toBe(10);
    expect(server.last().path).toBe('/live?ids=3,5&since=6&wait=25');
  });

  it('stops when the page goes, and starts over when what it shows changes', async () => {
    const { rerender, unmount } = renderHook(({ ids }) => useLive(ids, { call: server.call }), { initialProps: { ids: [1] } });
    const first = server.last();
    rerender({ ids: [1, 2] });
    expect(first.stopped).toBe(true);
    expect(server.last().path).toBe('/live?ids=1,2&since=-1&wait=0');
    unmount();
    expect(server.last().stopped).toBe(true);
  });

  it('tries again after a while when the server is away', async () => {
    vi.useFakeTimers();
    renderHook(() => useLive([1], { call: server.call, retryMs: 1000 }));
    await act(async () => server.last().reject(new Error('Requestarr is not answering')));
    expect(server.asked).toHaveLength(1);
    await act(async () => vi.advanceTimersByTimeAsync(1000));
    expect(server.asked).toHaveLength(2);
  });
});
