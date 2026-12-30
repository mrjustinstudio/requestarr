import BookOpen from 'lucide-react/icons/book-open';
import Gamepad2 from 'lucide-react/icons/gamepad-2';
import Headphones from 'lucide-react/icons/headphones';
import Play from 'lucide-react/icons/play';
import { playUrl, playWords } from '../badges.js';
import { t } from '../i18n.js';

// The icon for each kind of link: play for Plex, Jellyfin and Emby, a book
// for reading, headphones for listening, a game pad for Arcadarr.
const ICON = { play: Play, read: BookOpen, listen: Headphones, open: Gamepad2 };

// "Play on Plex", "Read in Bookend": opens what's there in the app it lives
// in, in a new tab. Nothing when there's no link. ``main``: the page's main
// button (a title page's row, when it's on the server).
export default function PlayLink({ play, title, className = '', main = false }) {
  const url = playUrl(play);
  if (!url) return null;
  const words = playWords(play);
  const Icon = ICON[play.verb] || ICON.open;
  return (
    <a href={url} target="_blank" rel="noopener noreferrer"
      aria-label={title ? t('{words}: {title}', { words, title }) : words}
      className={`${main ? 'btn' : 'btn-quiet'} inline-flex w-max items-center gap-1.5 ${className}`}>
      {play.verb === 'play'
        ? <Icon size={14} stroke="none" fill="currentColor" aria-hidden="true" className="shrink-0" />
        : <Icon size={16} strokeWidth={2} aria-hidden="true" className="shrink-0" />}
      {words}
    </a>
  );
}
