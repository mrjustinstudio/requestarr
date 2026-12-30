import UserRound from 'lucide-react/icons/user-round';
import { pictureFor } from '../avatars.js';
import { withBase } from '../base.js';

// A profile picture: your photo, a built-in picture, or a plain person
// icon. It's decoration next to a name, so screen readers skip it unless a
// label is given.
export default function Avatar({ avatar, size = 28, label }) {
  const a11y = label ? { role: 'img', 'aria-label': label } : { 'aria-hidden': true };
  const box = { width: size, height: size };
  if (avatar?.photo) {
    return (
      <img
        src={avatar.photo.startsWith('/') ? withBase(avatar.photo) : avatar.photo}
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
      <UserRound size={size * 0.6} strokeWidth={2} aria-hidden="true" />
    </span>
  );
}
