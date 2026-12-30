import { useEffect, useState } from 'react';
import { N, t } from './i18n.js';

// Said once a search has run this long, so a slow one doesn't look stuck.
export const SLOW_MS = 8000;
export const SLOW_WORDS = N('Still looking. Some searches take a little longer.');

// How long a search shows at least, so even an instant answer is noticed.
export const SHOW_MS = 400;

// Runs `done` now, or once the search that began at `began` has shown that
// long. Never waits longer, even if the device's clock was set back.
export function onceShown(began, done) {
  const left = Math.min(SHOW_MS, SHOW_MS - (Date.now() - began));
  if (left > 0) setTimeout(done, left);
  else done();
}

// Both name the search, so nobody wonders which one they belong to.
export const searchingFor = (words) => t('Searching for “{words}”…', { words: words.trim() });
export const nothingFor = (words) => t('Nothing found for “{words}”', { words: words.trim() });

// True once the search named by `searching` has run for 8 seconds. Give each
// search its own value (what was asked for); null means nothing is running.
export function useSlow(searching) {
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    if (!searching) return undefined;
    const timer = setTimeout(() => setSlow(true), SLOW_MS);
    return () => {
      clearTimeout(timer);
      setSlow(false);
    };
  }, [searching]);
  return slow;
}
