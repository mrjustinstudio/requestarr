// Words for better copies and for episodes asked for one by one.
import { t, tp } from './i18n.js';

// Episodes asked for one by one: "S2: E3, E5", or "S2: 12 episodes"; asked
// as the missing ones, "S2: 4 missing episodes".
export function episodeWords(list, missing = false) {
  return (list || [])
    .map(({ season, episodes }) => {
      if (missing) return tp(episodes.length, 'S{season}: {n} missing episode', 'S{season}: {n} missing episodes', { season });
      return episodes.length > 4
        ? tp(episodes.length, 'S{season}: {n} episode', 'S{season}: {n} episodes', { season })
        : t('S{season}: {episodes}', { season, episodes: episodes.map((n) => t('E{n}', { n })).join(', ') });
    })
    .join('; ');
}

// What to say once a better copy is asked for.
export function betterNotice(req) {
  return req.status === 'pending'
    ? t('Asked for a better copy of {title}. An admin will look at it.', { title: req.title })
    : t('Looking for a better copy of {title} now.', { title: req.title });
}
