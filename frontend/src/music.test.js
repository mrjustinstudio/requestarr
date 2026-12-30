import { describe, expect, it } from 'vitest';
import { albumState, albumsNotice, askable, missing, trackLength } from './music.js';

describe('music', () => {
  it('says how long a track is', () => {
    expect(trackLength(7)).toBe('0:07');
    expect(trackLength(187)).toBe('3:07');
    expect(trackLength(3725)).toBe('1:02:05');
    expect(trackLength(null)).toBe('');
  });

  it('says where an album stands', () => {
    expect(albumState({ state: 'available' })).toBe('On the server');
    expect(albumState({ state: 'partial', tracks_have: 3, tracks_total: 10 })).toBe('3 of 10 tracks');
    expect(albumState({ state: 'requested' })).toBe('Requested');
    expect(albumState({ state: 'none' })).toBe('Not here yet');
  });

  it('knows what can be asked for, and what only joined', () => {
    expect(missing({ state: 'none' })).toBe(true);
    expect(missing({ state: 'partial' })).toBe(true);
    expect(missing({ state: 'none', mine: true })).toBe(false);
    expect(missing({ state: 'none', joinable: true })).toBe(false);
    expect(askable({ state: 'none', joinable: true })).toBe(true);
    expect(askable({ state: 'available', joinable: true })).toBe(false);
    expect(askable({ state: 'requested' })).toBe(false);
  });

  it('sums up asking for several albums, for you or someone else', () => {
    const two = { requests: [{ title: 'A', status: 'approved' }, { title: 'B', status: 'approved' }], joined: 0, skipped: [] };
    expect(albumsNotice(two)).toBe('2 albums requested and on the way.');
    expect(albumsNotice(two, 'Sam')).toBe('2 albums are requested for Sam and on their way.');
    expect(albumsNotice({ requests: [], joined: 2, skipped: ['C'] }, 'Sam')).toBe(
      'Sam is on the list for 2 albums someone else asked for. 1 was already on the server or theirs.',
    );
  });
});
