import { useEffect, useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router';
import { api } from '../api.js';
import { FORMAT_CHOICES, bulkNotice, formatsFor, savedChoice, standing } from '../books.js';
import { authorPath } from '../kinds.js';
import { bookCount, bookKey, missing, placeLine, standLine, tooMany } from '../series.js';
import FormatChoice from '../components/FormatChoice.jsx';
import { PosterGrid } from '../components/Posters.jsx';
import { BackButton } from './Title.jsx';
import { BookCard, GroupPick } from './Author.jsx';

// A book series: its main books in reading order with the missing ones
// ticked, then short stories, companions and box sets, not ticked. Tick what
// you want and request it in one go.
function Details({ id, start }) {
  const [series, setSeries] = useState(null);
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);
  const [choice, setChoice] = useState(start);
  // Ticks people changed themselves: key -> on or off. The rest follow what's missing.
  const [touched, setTouched] = useState(() => new Map());
  const formats = formatsFor(choice);

  useEffect(() => {
    let live = true;
    api(`/series/${id}`).then((s) => live && setSeries(s), (err) => live && setError(err.message));
    return () => {
      live = false;
    };
  }, [id]);

  if (!series) {
    return (
      <div className="space-y-4">
        <BackButton />
        {error ? <p role="alert" className="text-sm text-red-400">{error}</p> : <p className="text-sm text-zinc-400">Loading the series…</p>}
      </div>
    );
  }

  const all = [...series.books, ...series.extras];
  const can = (b) => standing(b, formats) === 'none';
  const ticked = (b) => can(b) && (touched.get(bookKey(b)) ?? (b.part === 'main' && b.out));
  const chosen = all.filter(ticked);
  const problem = tooMany(chosen, formats, series.limit);
  const set = (list, on) => setTouched((was) => new Map([...was, ...list.map((b) => [bookKey(b), on])]));

  const request = async () => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const body = { items: chosen.map((b) => ({ provider: b.provider, foreign_id: b.foreign_id })), formats, series: series.id };
      setNotice(bulkNotice(await api('/requests/books', { method: 'POST', body })));
      // What was left out stays left out.
      setTouched(new Map(all.map((b) => [bookKey(b), false])));
      setSeries(await api(`/series/${id}`));
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const group = (title, books) => books.length > 0 && (
    <section aria-label={title}>
      <div className="mb-3 flex flex-wrap items-center gap-3">
        <h2 className="text-lg font-medium">{title} <span className="text-sm font-normal text-zinc-500">({books.length})</span></h2>
        <GroupPick name={title} books={books} formats={formats} busy={busy} onSet={set}
          picked={new Set(books.filter(ticked).map(bookKey))} />
      </div>
      <PosterGrid>
        {books.map((b) => (
          <BookCard key={bookKey(b)} book={b} line={placeLine(b)} formats={formats} busy={busy} selecting
            checked={ticked(b)} onToggle={() => set([b], !ticked(b))} />
        ))}
      </PosterGrid>
    </section>
  );

  return (
    <article className="space-y-8">
      <BackButton />
      <div className="space-y-3">
        <div className="space-y-1">
          <h1 className="text-2xl font-semibold leading-tight">{series.name}</h1>
          {series.author && (
            <p className="text-zinc-300">by <Link to={authorPath(series.author)} className="text-amber-300 hover:underline">{series.author}</Link></p>
          )}
          <p className="text-sm text-zinc-400">{bookCount(series.books.length)}: {standLine(series.books, formats)}</p>
        </div>
        <FormatChoice value={choice} onChange={setChoice} disabled={busy} />
        <p className="text-sm text-zinc-400">
          {all.some(can)
            ? `${missing(series.books, formats).length ? 'The missing books are ticked. ' : ''}Tick what you want, then Request selected at the bottom.`
            : 'Every book is on the server or requested.'}
        </p>
      </div>
      {group('Books in order', series.books)}
      {group('Short stories, companions and box sets', series.extras)}
      {(all.some(can) || error || notice) && (
        <div className="sticky bottom-3 z-10 space-y-3 rounded-lg border border-zinc-700 bg-zinc-900/95 p-3 shadow-lg backdrop-blur">
          {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
          {notice && <p role="status" className="text-sm text-emerald-400">{notice}</p>}
          {problem && <p className="text-sm text-amber-300">{problem}</p>}
          {all.some(can) && (
            <div className="flex flex-wrap items-center gap-3">
              <span className="text-sm">{bookCount(chosen.length)} selected</span>
              <button className="btn h-10" disabled={busy || chosen.length === 0 || !!problem} onClick={request}>
                Request selected ({chosen.length})
              </button>
            </div>
          )}
        </div>
      )}
      <p className="text-xs text-zinc-500">Series come from Hardcover, through Bindarr.</p>
    </article>
  );
}

export default function SeriesPage() {
  const { id } = useParams();
  const [params] = useSearchParams();
  const as = params.get('as');
  return <Details key={id} id={id} start={FORMAT_CHOICES.some(([k]) => k === as) ? as : savedChoice()} />;
}
