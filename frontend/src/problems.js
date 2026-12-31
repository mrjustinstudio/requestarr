// Problem reports: what can be reported, the reasons for each kind, and
// the words the Problems page uses for a replacement.
import { t, tp } from './i18n.js';

// What the server needs to find something on the server, or null when it
// isn't there (nothing to report yet).
export function onServer(item) {
  if (!item) return null;
  if (item.kind === 'movie' && item.state === 'available') return { kind: 'movie', tmdb_id: item.tmdb_id };
  if (item.kind === 'tv' && (item.seasons || []).some((s) => s.state === 'available')) {
    return { kind: 'tv', tvdb_id: item.tvdb_id };
  }
  if (item.kind === 'book' && (item.formats || []).some((f) => f.state === 'available')) {
    return { kind: 'book', provider: item.provider, foreign_id: item.foreign_id };
  }
  if (item.kind === 'game' && item.state === 'available' && item.provider) {
    return { kind: 'game', provider: item.provider, foreign_id: item.foreign_id, platform: item.platform };
  }
  if (item.kind === 'comic' && item.scope === 'issue' && item.state === 'available' && item.target) {
    return { kind: 'comic', provider: 'comicvine', foreign_id: item.target };
  }
  // An album with tracks in Lidarr (one only a media server has can't be fixed here).
  if (item.kind === 'music' && item.scope === 'album' && item.tracks_have > 0) {
    return { kind: 'music', provider: 'musicbrainz', foreign_id: item.foreign_id };
  }
  // A manga series with volumes in Bindarr.
  if (item.kind === 'manga' && item.have > 0) {
    return { kind: 'manga', provider: 'anilist', foreign_id: item.foreign_id };
  }
  // A magazine with issues in Bindarr (by its name's key).
  if (item.kind === 'magazine' && item.in_bindarr && item.have > 0) {
    return { kind: 'magazine', provider: 'name', foreign_id: item.foreign_id };
  }
  // A podcast with episodes in Audiobookshelf (by Apple's number).
  if (item.kind === 'podcast' && item.in_audiobookshelf && item.have > 0) {
    return { kind: 'podcast', provider: 'itunes', foreign_id: item.foreign_id };
  }
  return null;
}

// The reasons that fit a kind, in the server's order, in that kind's words.
// "Other" always comes last and asks for your own words.
export function reasonsFor(types, kind) {
  const fit = types.filter((t) => t.kinds.includes(kind));
  return fit
    .map((reason) => ({
      type: reason.type,
      label: reason.type === 'other' ? t('Other: type your own') : reason.labels?.[kind] || reason.label,
      noteNeeded: reason.note_needed ?? reason.type === 'other',
    }))
    .sort((a, b) => (a.type === 'other') - (b.type === 'other'));
}

// Reasons where "when does it happen" helps.
export const TIME_FITS = ['sound', 'audio', 'subtitles', 'picture', 'play', 'other'];

export function sizeWords(bytes) {
  if (!bytes) return null;
  const gb = bytes / 1e9;
  return gb >= 1 ? `${gb.toFixed(1)} GB` : `${Math.round(bytes / 1e6)} MB`;
}

// "Bluray-1080p · 9.0 GB · English, French · 40 seeders · Nyaa · 12 days old"
export function releaseLine(r) {
  return [
    r.quality,
    sizeWords(r.size),
    r.languages?.length ? r.languages.join(', ') : null,
    r.protocol === 'torrent' && r.seeders !== null && r.seeders !== undefined
      ? tp(r.seeders, '{n} seeder', '{n} seeders')
      : null,
    r.indexer,
    r.age_days !== null && r.age_days !== undefined ? tp(r.age_days, '{n} day old', '{n} days old') : null,
  ]
    .filter(Boolean)
    .join(' · ');
}

// "S01E02.mkv" or "S01E01.mkv, S01E02.mkv and 8 more"
export function filesWords(files) {
  if (files.length <= 3) return files.join(', ');
  return t('{files} and {more} more', { files: files.slice(0, 2).join(', '), more: files.length - 2 });
}
