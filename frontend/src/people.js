import { N, labels, t, tp } from './i18n.js';

// TMDB's crew jobs the server keeps (services/titles.py), in words.
const JOBS = labels({
  Director: N('Director'),
  Screenplay: N('Screenplay'),
  Writer: N('Writer'),
  Story: N('Story'),
  Novel: N('Novel'),
  Characters: N('Characters'),
  Teleplay: N('Teleplay'),
  Book: N('Book'),
  Creator: N('Creator'),
});

export function jobWords(jobs) {
  return jobs.map((j) => JOBS[j] || j).join(', ');
}

// TMDB's departments, for "Known for".
const KNOWN_FOR = labels({
  Acting: N('Known for acting'),
  Directing: N('Known for directing'),
  Writing: N('Known for writing'),
  Production: N('Known for production'),
  Sound: N('Known for sound'),
  Camera: N('Known for camera'),
  Editing: N('Known for editing'),
  Art: N('Known for art'),
  Crew: N('Known for crew'),
  Lighting: N('Known for lighting'),
  'Costume & Make-Up': N('Known for costume & make-up'),
  'Visual Effects': N('Known for visual effects'),
  Creator: N('Known for creator'),
});

export function knownForWords(department) {
  return KNOWN_FOR[department] || t('Known for {what}', { what: department.toLowerCase() });
}

// Film strip cards for people nobody has a photo of: a colour picked from
// the person's TMDB number, so they keep it on every page.
export const STRIPS = ['#fbbf24', '#0ea5e9', '#dc2626', '#14b8a6'];
export const LETTERS = ['#fbbf24', '#38bdf8', '#f87171', '#2dd4bf'];

export function filmLook(id) {
  const n = Math.abs(Number(id) || 0) % STRIPS.length;
  return { strip: STRIPS[n], letters: LETTERS[n] };
}

// "Mathew Mackay" -> "MM"; one name -> its first letter.
export function initials(name) {
  const words = String(name || '').trim().split(/\s+/).filter(Boolean);
  return words
    .slice(0, 2)
    .map((w) => Array.from(w)[0])
    .join('')
    .toUpperCase();
}

// The one line under a cast member's name: who they play, else how many
// episodes they're in.
export function castLine(c) {
  if (c.character) return c.character;
  if (c.episodes) return tp(c.episodes, '{n} episode', '{n} episodes');
  return '';
}
