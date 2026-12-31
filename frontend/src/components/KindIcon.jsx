// What a search result is, as a small icon at the start of its Request bar:
// a movie, a TV show, a game, a comic, music, manga, a magazine, a podcast, an ebook or an audiobook (a book shows
// the formats picked). Screen readers hear the words, e.g. "Ebook and audiobook".
// The ebook, audiobook and comic icons are Bookend's, so the two apps show a
// format the same way.
import BookImage from 'lucide-react/icons/book-image';
import BookOpen from 'lucide-react/icons/book-open';
import Captions from 'lucide-react/icons/captions';
import Film from 'lucide-react/icons/film';
import Gamepad2 from 'lucide-react/icons/gamepad-2';
import Headphones from 'lucide-react/icons/headphones';
import LayoutPanelLeft from 'lucide-react/icons/layout-panel-left';
import Music from 'lucide-react/icons/music';
import Newspaper from 'lucide-react/icons/newspaper';
import Podcast from 'lucide-react/icons/podcast';
import Tv from 'lucide-react/icons/tv';
import TvMinimalPlay from 'lucide-react/icons/tv-minimal-play';
import { N, currentLanguage, labels, t } from '../i18n.js';

const WORD = labels({
  movie: N('Movie'),
  tv: N('TV show'),
  game: N('Game'),
  comic: N('Comic'),
  music: N('Music'),
  manga: N('Manga'),
  magazine: N('Magazine'),
  podcast: N('Podcast'),
  youtube: N('YouTube channel'),
  subtitles: N('Subtitles'),
  ebook: N('Ebook'),
  audiobook: N('Audiobook'),
});

const DRAWING = {
  movie: Film,
  tv: Tv,
  game: Gamepad2,
  comic: LayoutPanelLeft,
  music: Music,
  manga: BookImage,
  magazine: Newspaper,
  podcast: Podcast,
  youtube: TvMinimalPlay,
  subtitles: Captions,
  ebook: BookOpen,
  audiobook: Headphones,
};

function label(kinds) {
  const words = kinds.map((k) => WORD[k]);
  if (words.length < 2) return words[0];
  // "Movies and tv seasons" in English; other languages keep their capitals.
  const last = words[words.length - 1];
  return t('{first} and {last}', {
    first: words.slice(0, -1).join(', '),
    last: currentLanguage() === 'en' ? last.toLowerCase() : last,
  });
}

export function KindIcon({ kinds }) {
  const known = kinds.filter((k) => WORD[k]);
  if (known.length === 0) return null;
  const name = label(known);
  return (
    <span role="img" aria-label={name} title={name}
      className="flex h-10 shrink-0 items-center gap-1.5 rounded-md border border-zinc-700 px-2.5 text-zinc-400">
      {known.map((k) => {
        const Icon = DRAWING[k];
        return <Icon key={k} size={20} strokeWidth={1.8} aria-hidden="true" focusable="false" />;
      })}
    </span>
  );
}
