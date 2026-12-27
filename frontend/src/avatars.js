// The built-in profile pictures: an emoji on a coloured circle. The phone
// and TV apps have the same list (mobile/src/lib/avatars.js); the server
// only knows the names.
export const PICTURES = [
  { name: 'fox', label: 'Fox', emoji: '🦊', color: '#ea580c' },
  { name: 'cat', label: 'Cat', emoji: '🐱', color: '#ca8a04' },
  { name: 'dog', label: 'Dog', emoji: '🐶', color: '#92400e' },
  { name: 'panda', label: 'Panda', emoji: '🐼', color: '#475569' },
  { name: 'owl', label: 'Owl', emoji: '🦉', color: '#7c3aed' },
  { name: 'octopus', label: 'Octopus', emoji: '🐙', color: '#db2777' },
  { name: 'rocket', label: 'Rocket', emoji: '🚀', color: '#2563eb' },
  { name: 'controller', label: 'Game controller', emoji: '🎮', color: '#16a34a' },
  { name: 'film', label: 'Film', emoji: '🎬', color: '#dc2626' },
  { name: 'book', label: 'Books', emoji: '📚', color: '#0d9488' },
  { name: 'music', label: 'Music', emoji: '🎵', color: '#4f46e5' },
  { name: 'popcorn', label: 'Popcorn', emoji: '🍿', color: '#e11d48' },
];

export const pictureFor = (name) => PICTURES.find((p) => p.name === name) || null;
