import { SLOW_WORDS, nothingFor, searchingFor, useSlow } from '../searching.js';

// What every search shows while it runs, the same way in all our apps: a
// spinner and "Searching…" in the button, pulsing placeholders shaped like
// the results, and a line after 8 seconds. With reduced motion on, nothing
// moves but the words stay.

export function Spinner({ className = 'size-4' }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" aria-hidden="true" className={`${className} shrink-0 motion-safe:animate-spin`}>
      <circle cx="12" cy="12" r="9" stroke="currentColor" strokeWidth="3" className="opacity-25" />
      <path d="M21 12a9 9 0 0 0-9-9" stroke="currentColor" strokeWidth="3" strokeLinecap="round" />
    </svg>
  );
}

// A Search button. While `searching` it can't be pressed again but keeps the
// keyboard's focus, which a disabled button would lose.
export function SearchButton({ searching, disabled = false, className = 'btn', children = 'Search', ...rest }) {
  return (
    <button {...rest} className={`${className} ${searching ? 'cursor-progress' : ''}`} disabled={disabled && !searching}
      aria-disabled={searching || undefined} aria-busy={searching || undefined}>
      {searching ? <span className="flex items-center justify-center gap-2"><Spinner />Searching…</span> : children}
    </button>
  );
}

const Bar = ({ className }) => <div className={`rounded-sm bg-zinc-700/80 ${className}`} />;

// One grey card shaped like the result it stands in for (pages/Search.jsx and
// components/BookCard.jsx).
function GreyCard({ kind }) {
  if (kind === 'book') {
    return (
      <li className="card flex min-h-44 overflow-hidden p-0">
        <div className="w-28 shrink-0 bg-zinc-700/80 sm:w-32" />
        <div className="flex min-w-0 flex-1 flex-col gap-2 p-3 sm:p-4">
          <Bar className="h-5 w-4/5" />
          <Bar className="h-4 w-1/2" />
          <Bar className="h-4 w-1/3" />
          <Bar className="mt-auto h-8 w-full" />
          <Bar className="h-10 w-full" />
        </div>
      </li>
    );
  }
  return (
    <li className="card flex gap-4">
      <div className="aspect-[2/3] w-20 shrink-0 rounded-sm bg-zinc-700/80" />
      <div className="flex min-w-0 flex-1 flex-col gap-2">
        <Bar className="h-5 w-3/4" />
        <Bar className="h-4 w-1/4" />
        <Bar className="h-4 w-full" />
        {kind !== 'person' && <Bar className="mt-auto h-10 w-full" />}
      </div>
    </li>
  );
}

// What's said about the search for `words`: that it's running, a line after
// 8 seconds, and when nothing turned up; a screen reader also hears how many
// did. The box stays on the page while empty, so screen readers notice when
// words arrive.
export function SearchSays({ searching, found, words }) {
  const slow = useSlow(searching);
  return (
    <div aria-live="polite">
      {searching && <p className="mb-3 text-sm wrap-anywhere text-zinc-300">{searchingFor(words)}</p>}
      {searching && slow && <p className="mb-3 text-sm text-zinc-300">{SLOW_WORDS}</p>}
      {!searching && found > 0 && <span className="sr-only">{found === 1 ? '1 result' : `${found} results`}</span>}
      {!searching && found === 0 && <p className="text-sm wrap-anywhere text-zinc-400">{nothingFor(words)}</p>}
    </div>
  );
}

export function GreyCards({ kind, count = 6 }) {
  return (
    <ul aria-hidden="true" data-testid="searching" className="grid gap-3 motion-safe:animate-pulse @2xl:grid-cols-2 @7xl:grid-cols-3">
      {Array.from({ length: count }, (_, i) => <GreyCard key={i} kind={kind} />)}
    </ul>
  );
}

// Grey lines for a list that's being looked up (copies of a file, say).
export function GreyRows({ count = 4 }) {
  return (
    <div aria-hidden="true" data-testid="searching" className="space-y-3 rounded-md border border-zinc-800 p-3 motion-safe:animate-pulse">
      {Array.from({ length: count }, (_, i) => (
        <div key={i} className="space-y-2">
          <Bar className="h-4 w-11/12" />
          <Bar className="h-3 w-1/2" />
        </div>
      ))}
    </div>
  );
}
