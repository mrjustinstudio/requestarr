import { N, labels, t } from './i18n.js';
import { languageName } from './place.js';
import { useContext } from 'react';
import { SetUp } from './setUp.js';

// Subtitles through Bazarr (components/Subtitles.jsx): on only when the
// server says Bazarr is connected and the role can ask for subtitles (an
// older server that doesn't say shows none).
export const useSubtitlesOn = () => Boolean(useContext(SetUp).kinds?.includes('subtitles'));

// The language in the person's own language, or Bazarr's English name.
export function langName(lang) {
  const shown = languageName(lang.code);
  return shown && shown.toLowerCase() !== lang.code ? shown : lang.name;
}

export const PROBLEMS = labels({ missing: N('Missing'), wrong: N('Wrong'), sync: N('Out of sync') });

// "English, German (in the video)" and "French".
export function haveWords(have) {
  return have
    .map((s) => (s.inside && !s.file ? t('{language} (in the video)', { language: langName(s) }) : langName(s)))
    .join(', ');
}

// What to say after asking.
export function subtitlesNotice(req) {
  const what = req.note || '';
  if (req.joined) return t("You're on the list for those. You'll hear when they're in.");
  if (req.status === 'approved') return t('Asked for: {what}. Bazarr is on it now.', { what });
  if (req.status === 'failed') return t('Asked for: {what}, but sending it on failed: {error}', { what, error: req.error });
  return t('Asked for: {what}. It waits for approval.', { what });
}
