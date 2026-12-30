import { N } from './i18n.js';

// The built-in profile pictures: an emoji on a coloured circle. The phone
// and TV apps have the same list (mobile/src/lib/avatars.js); the server
// only knows the names. Labels are shown with t(pic.label).
export const PICTURES = [
  { name: 'fox', label: N('Fox'), emoji: '🦊', color: '#ea580c' },
  { name: 'cat', label: N('Cat'), emoji: '🐱', color: '#ca8a04' },
  { name: 'dog', label: N('Dog'), emoji: '🐶', color: '#92400e' },
  { name: 'panda', label: N('Panda'), emoji: '🐼', color: '#475569' },
  { name: 'owl', label: N('Owl'), emoji: '🦉', color: '#7c3aed' },
  { name: 'octopus', label: N('Octopus'), emoji: '🐙', color: '#db2777' },
  { name: 'rocket', label: N('Rocket'), emoji: '🚀', color: '#2563eb' },
  { name: 'controller', label: N('Game controller'), emoji: '🎮', color: '#16a34a' },
  { name: 'film', label: N('Film'), emoji: '🎬', color: '#dc2626' },
  { name: 'book', label: N('Books'), emoji: '📚', color: '#0d9488' },
  { name: 'music', label: N('Music'), emoji: '🎵', color: '#4f46e5' },
  { name: 'popcorn', label: N('Popcorn'), emoji: '🍿', color: '#e11d48' },
];

export const pictureFor = (name) => PICTURES.find((p) => p.name === name) || null;
