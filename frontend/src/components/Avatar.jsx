import { pictureFor } from '../avatars.js';

// A profile picture: your photo, a built-in picture, or a plain person
// icon. It's decoration next to a name, so screen readers skip it unless a
// label is given.
export default function Avatar({ avatar, size = 28, label }) {
  const a11y = label ? { role: 'img', 'aria-label': label } : { 'aria-hidden': true };
  const box = { width: size, height: size };
  if (avatar?.photo) {
    return (
      <img
        src={avatar.photo}
        alt={label || ''}
        width={size}
        height={size}
        className="shrink-0 rounded-full object-cover"
        style={box}
      />
    );
  }
  const pic = pictureFor(avatar?.picture);
  if (pic) {
    return (
      <span
        {...a11y}
        className="inline-flex shrink-0 items-center justify-center rounded-full"
        style={{ ...box, backgroundColor: pic.color, fontSize: size * 0.55, lineHeight: 1 }}
      >
        {pic.emoji}
      </span>
    );
  }
  return (
    <span {...a11y} className="inline-flex shrink-0 items-center justify-center rounded-full bg-zinc-700 text-zinc-300" style={box}>
      <svg viewBox="0 0 24 24" width={size * 0.6} height={size * 0.6} fill="currentColor">
        <path d="M12 12a4.5 4.5 0 1 0 0-9 4.5 4.5 0 0 0 0 9Zm0 2c-4.2 0-8 2.1-8 5v2h16v-2c0-2.9-3.8-5-8-5Z" />
      </svg>
    </span>
  );
}
