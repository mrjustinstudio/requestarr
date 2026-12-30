// Music through Lidarr: where an artist's or album's page is, the groups
// an artist's page has, and the words for where an album stands.
import { N, labels, t, tp } from './i18n.js';

export const artistPath = (id) => `/music/artist/${encodeURIComponent(id)}`;
export const albumPath = (id) => `/music/album/${encodeURIComponent(id)}`;

// An artist's page, in the server's order.
export const GROUP_NAME = labels({
  album: N('Albums'),
  ep: N('EPs'),
  single: N('Singles'),
  live: N('Live'),
  compilation: N('Compilations'),
  other: N('Other'),
});

// Lidarr's own words for the main kind of release.
const TYPE_WORD = labels({ Album: N('Album'), EP: N('EP'), Single: N('Single'), Broadcast: N('Broadcast'), Other: N('Other') });
export const typeWord = (type) => (type ? TYPE_WORD[type] || type : null);

// Lidarr's and MusicBrainz's words for the other kinds a release can be.
const SECONDARY = labels({
  Compilation: N('Compilation'),
  Soundtrack: N('Soundtrack'),
  Spokenword: N('Spoken word'),
  Interview: N('Interview'),
  Audiobook: N('Audiobook'),
  'Audio drama': N('Audio drama'),
  Live: N('Live'),
  Remix: N('Remix'),
  'DJ-mix': N('DJ mix'),
  'Mixtape/Street': N('Mixtape'),
  Demo: N('Demo'),
  'Field recording': N('Field recording'),
});
export const secondaryWord = (word) => SECONDARY[word] || word;

const STATE = labels({ available: N('On the server'), requested: N('Requested'), none: N('Not here yet') });

// Where an album stands: on the server ("On Plex" when a media server has
// it), some of its tracks, wanted, or not here.
export function albumState(album) {
  if (album.state === 'available' && album.on) return t('On {place}', { place: album.on });
  if (album.state === 'partial') {
    return t('{have} of {total} tracks', { have: album.tracks_have, total: album.tracks_total });
  }
  return STATE[album.state] || STATE.none;
}

// Not here (or only some tracks), and nobody has asked: a new request.
export const missing = (album) => !album.mine && !album.joinable && (album.state === 'none' || album.state === 'partial');
// A new request, or someone else's to join.
export const askable = (album) => missing(album) || (!album.mine && album.state !== 'available' && Boolean(album.joinable));

// "3:07", or "1:02:15" for over an hour.
export function trackLength(seconds) {
  if (!seconds && seconds !== 0) return '';
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = String(seconds % 60).padStart(2, '0');
  return h ? `${h}:${String(m).padStart(2, '0')}:${s}` : `${m}:${s}`;
}

// What to say after asking for some of an artist's albums at once
// (POST /requests/music). ``user``: who it was asked for, when not you.
export function albumsNotice(out, user = null) {
  const reqs = out.requests || [];
  const parts = [];
  if (reqs.length) {
    const one = reqs.length === 1;
    const title = reqs[0].title;
    if (user && reqs.every((r) => r.status === 'approved')) {
      parts.push(one
        ? t('{title} is requested for {user} and on its way.', { title, user })
        : tp(reqs.length, '{n} album is requested for {user} and on its way.', '{n} albums are requested for {user} and on their way.', { user }));
    } else if (reqs.every((r) => r.status === 'approved')) {
      parts.push(one
        ? t('{title} requested and on the way.', { title })
        : tp(reqs.length, '{n} album requested and on the way.', '{n} albums requested and on the way.'));
    } else if (reqs.some((r) => r.status === 'failed')) {
      parts.push(one
        ? t("{title} requested, but it couldn't be sent on yet.", { title })
        : tp(reqs.length, "{n} album requested, but it couldn't be sent on yet.", "{n} albums requested, but some couldn't be sent on yet."));
    } else {
      parts.push(one
        ? t('{title} requested. It waits for approval.', { title })
        : tp(reqs.length, '{n} album requested. It waits for approval.', '{n} albums requested. They wait for approval.'));
    }
  }
  if (out.joined) {
    parts.push(user
      ? tp(out.joined, '{user} is on the list for {n} album someone else asked for.', '{user} is on the list for {n} albums someone else asked for.', { user })
      : tp(out.joined, "You're on the list for {n} album someone else asked for.", "You're on the list for {n} albums someone else asked for."));
  }
  if (out.skipped && out.skipped.length) {
    parts.push(user
      ? tp(out.skipped.length, '{n} was already on the server or theirs.', '{n} were already on the server or theirs.')
      : tp(out.skipped.length, '{n} was already on the server or yours.', '{n} were already on the server or yours.'));
  }
  return parts.join(' ');
}
