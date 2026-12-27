// What a search result is, as a small icon at the start of its Request bar:
// a movie, a TV show, a game, a comic, an ebook or an audiobook (a book shows
// the formats picked). Screen readers hear the words, e.g. "Ebook and audiobook".
// The ebook, audiobook and comic drawings are Bookend's, so the two apps show
// a format the same way.

const WORD = {
  movie: 'Movie',
  tv: 'TV show',
  game: 'Game',
  comic: 'Comic',
  ebook: 'Ebook',
  audiobook: 'Audiobook',
};

const DRAWING = {
  movie: (
    <>
      <rect x="3.5" y="5" width="17" height="14" rx="1.5" />
      <path d="M7.5 5v14M16.5 5v14M3.5 9.5h4M3.5 14.5h4M16.5 9.5h4M16.5 14.5h4" />
    </>
  ),
  tv: (
    <>
      <rect x="3" y="6.5" width="18" height="12" rx="1.5" />
      <path d="m8.5 3 3.5 3.5L15.5 3M8 21h8" />
    </>
  ),
  game: (
    <>
      <path d="M7 8h10a4 4 0 0 1 4 4v1.5a3 3 0 0 1-5.4 1.8L14.5 14h-5l-1.1 1.3A3 3 0 0 1 3 13.5V12a4 4 0 0 1 4-4z" />
      <path d="M8 10.5v3M6.5 12h3M15.5 11h.01M17.5 13h.01" />
    </>
  ),
  comic: (
    <>
      <rect x="3.5" y="3.5" width="17" height="17" rx="1.5" />
      <path d="M3.5 11h9M12.5 3.5v17" />
    </>
  ),
  ebook: (
    <>
      <path d="M12 6.5c-1.8-1.3-4.5-2-8-2v13c3.5 0 6.2.7 8 2 1.8-1.3 4.5-2 8-2v-13c-3.5 0-6.2.7-8 2z" />
      <path d="M12 6.5v13" />
    </>
  ),
  audiobook: (
    <>
      <path d="M4.5 14v-2a7.5 7.5 0 0 1 15 0v2" />
      <rect x="3.5" y="13.5" width="4" height="6.5" rx="1.2" />
      <rect x="16.5" y="13.5" width="4" height="6.5" rx="1.2" />
    </>
  ),
};

function label(kinds) {
  const words = kinds.map((k) => WORD[k]);
  if (words.length < 2) return words[0];
  return `${words.slice(0, -1).join(', ')} and ${words[words.length - 1].toLowerCase()}`;
}

export function KindIcon({ kinds }) {
  const known = kinds.filter((k) => WORD[k]);
  if (known.length === 0) return null;
  const name = label(known);
  return (
    <span role="img" aria-label={name} title={name}
      className="flex h-10 shrink-0 items-center gap-1.5 rounded-md border border-zinc-700 px-2.5 text-zinc-400">
      {known.map((k) => (
        <svg key={k} width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8"
          strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
          {DRAWING[k]}
        </svg>
      ))}
    </span>
  );
}
