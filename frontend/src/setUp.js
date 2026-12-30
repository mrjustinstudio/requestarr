import { createContext, useContext } from 'react';
import { KINDS } from './kinds.js';
import { N, labels } from './i18n.js';

// What this server can search for and ask for: kinds whose app isn't
// connected are hidden everywhere (search filters, Discover, request
// buttons). From the sign-in status; an older server doesn't say, so every
// kind shows. `refresh` reads it again, after an admin connects an app.
export const SetUp = createContext({ kinds: null, along: false, rights: null, refresh: () => {} });

// What the signed-in profile's role lets it do besides asking. Unknown
// (an older server) allows everything: the server says no anyway.
const ALL_RIGHTS = { approve: true, see_others: true, report: true, better: true, free: true, along: true };

export function useReadyKinds() {
  return useContext(SetUp).kinds || KINDS;
}

// Watch as you go is offered: watch history comes from Plex, and this
// profile is linked to a Plex account.
export function useWatchAlong() {
  return !!useContext(SetUp).along;
}

export function useRights() {
  return { ...ALL_RIGHTS, ...(useContext(SetUp).rights || {}) };
}

// A show request's body, with Watch as you go when it was picked.
export function tvBody(item, extra = {}) {
  if (extra.along) return { kind: 'tv', tvdb_id: item.tvdb_id, seasons: [], along: true };
  const body = { kind: 'tv', tvdb_id: item.tvdb_id, seasons: extra.seasons };
  return extra.four_k ? { ...body, four_k: true } : body;
}

export function useRefreshSetUp() {
  return useContext(SetUp).refresh;
}

// The kinds Search offers: people come with movies or TV.
export function searchKinds(ready, all = [...KINDS, 'person']) {
  return all.filter((k) => (k === 'person' ? ready.includes('movie') || ready.includes('tv') : ready.includes(k)));
}

export const NOTHING_SET_UP = labels({
  admin: N('Nothing can be searched for or asked for yet. Connect Radarr, Sonarr, Lidarr, Bindarr or Arcadarr under Settings, Connections.'),
  user: N("Nothing can be searched for or asked for yet. An admin connects the server's apps first."),
});
