import { useState } from 'react';
import { Link } from 'react-router';
import { formatWords, formatsFor } from '../books.js';
import { authorPath, seriesPath } from '../kinds.js';
import { bookCount, bookKey, missing, placeLine, standLine, tooMany } from '../series.js';
import FormatChoice from './FormatChoice.jsx';
import { KindIcon } from './KindIcon.jsx';
import { Spinner } from './Searching.jsx';

// A series a book search is about: how many books, where they stand in the
// picked formats, and two ways to ask: all that's missing (it lists them and
// wants a yes first) or book by book.
function SeriesCard({ series, limit, busy, onRequest }) {
  const [choice, setChoice] = useState('both');
  const [asking, setAsking] = useState(false);
  const formats = formatsFor(choice);
  const todo = missing(series.books, formats);
  const problem = todo.length ? tooMany(todo, formats, limit) : null;
  const cover = series.books.find((b) => b.poster)?.poster;
  const path = seriesPath(series.id, choice);
  return (
    <li aria-label={`${series.name} series`} className="card flex min-h-44 overflow-hidden border-amber-500/40 p-0">
      <Link to={path} tabIndex={-1} aria-hidden="true" className="relative w-28 shrink-0 bg-zinc-800 sm:w-32">
        {cover && <img src={cover} alt="" loading="lazy" className="absolute inset-0 h-full w-full object-cover" />}
      </Link>
      <div className="flex min-w-0 flex-1 flex-col gap-1 p-3 sm:p-4">
        <p className="text-xs font-semibold uppercase tracking-wide text-amber-400">Series</p>
        <h3 className="line-clamp-2 font-medium"><Link to={path} className="hover:underline">{series.name}</Link></h3>
        {series.author && (
          <p className="truncate text-sm text-zinc-400">
            by <Link to={authorPath(series.author)} className="text-amber-400 hover:underline">{series.author}</Link>
          </p>
        )}
        <p className="text-sm text-zinc-300">{bookCount(series.books.length)}: {standLine(series.books, formats)}</p>
        <div className="mt-auto space-y-2 pt-2">
          <FormatChoice fill value={choice} disabled={busy} label={`Format of the ${series.name} series`}
            onChange={(c) => { setChoice(c); setAsking(false); }} />
          {problem && <p className="text-sm text-amber-300">{problem}{todo.length > 1 && limit?.remaining !== 0 && ' Pick some with Choose books.'}</p>}
          {asking && !problem ? (
            <div className="space-y-2">
              <p className="text-sm">Request {todo.length === 1 ? 'this 1 book' : `these ${todo.length} books`} as {formatWords(formats)}?</p>
              <ul className="max-h-56 space-y-1 overflow-y-auto text-sm text-zinc-300">
                {todo.map((b) => <li key={bookKey(b)}><span className="text-zinc-500">{placeLine(b)}</span> {b.title}</li>)}
              </ul>
              <div className="flex gap-2">
                <button className="btn h-10 flex-auto whitespace-nowrap px-2" disabled={busy} onClick={() => { setAsking(false); onRequest(todo, formats, series); }}>
                  Yes, request {todo.length}
                </button>
                <button className="btn-quiet h-10 flex-auto" onClick={() => setAsking(false)}>Cancel</button>
              </div>
            </div>
          ) : (
            <div className="flex flex-wrap items-center gap-2">
              <span className="order-2 sm:order-1"><KindIcon kinds={formats} /></span>
              {todo.length > 0 && (
                <button className="btn order-1 min-h-10 basis-full px-2 sm:order-2 sm:basis-0 sm:grow sm:whitespace-nowrap" disabled={busy || !!problem}
                  aria-label={`Request all ${todo.length} missing books of ${series.name}`} onClick={() => setAsking(true)}>
                  Request all {todo.length} missing
                </button>
              )}
              <Link to={path} aria-label={`${todo.length ? 'Choose books' : 'See the books'} of ${series.name}`}
                className="btn-quiet order-3 flex min-h-10 flex-1 items-center justify-center whitespace-nowrap text-center">
                {todo.length ? 'Choose books' : 'See the books'}
              </Link>
            </div>
          )}
        </div>
      </div>
    </li>
  );
}

// The card area above the books: grey while it's looked up, then the cards,
// or nothing at all.
export function SeriesCards({ looking, found, limit, busy, onRequest }) {
  if (!looking && found.length === 0) return null;
  return (
    <section aria-label="Series" className="mb-4">
      {looking && <p role="status" className="mb-3 flex items-center gap-2 text-sm text-zinc-300"><Spinner />Looking for series…</p>}
      <ul className={`grid gap-3 @2xl:grid-cols-2 @7xl:grid-cols-3 ${looking ? 'motion-safe:animate-pulse' : ''}`}>
        {looking ? (
          <li aria-hidden="true" data-testid="looking-for-series" className="card flex min-h-44 overflow-hidden p-0">
            <div className="w-28 shrink-0 bg-zinc-700/80 sm:w-32" />
            <div className="flex min-w-0 flex-1 flex-col gap-2 p-3 sm:p-4">
              {['h-4 w-1/4', 'h-5 w-3/5', 'h-4 w-4/5', 'mt-auto h-8 w-full', 'h-10 w-full'].map((c) => (
                <div key={c} className={`rounded-sm bg-zinc-700/80 ${c}`} />
              ))}
            </div>
          </li>
        ) : found.map((s) => <SeriesCard key={s.id} series={s} limit={limit} busy={busy} onRequest={onRequest} />)}
      </ul>
    </section>
  );
}
