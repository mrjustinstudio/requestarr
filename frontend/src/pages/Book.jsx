import { useCallback, useEffect, useState } from 'react';
import { Link, useParams } from 'react-router';
import { api } from '../api.js';
import { authorPath, requestedNotice, seriesPath } from '../kinds.js';
import { inSeries } from '../series.js';
import { lookingLines } from '../looking.js';
import { FORMAT_LABEL, STANDING_WORD, formatsFor, seriesLine, standing, startChoice } from '../books.js';
import FormatChoice from '../components/FormatChoice.jsx';
import { BackButton, BigPicture, Status } from './Title.jsx';
import { Bio } from './Person.jsx';
import { ReportButton } from '../components/ReportProblem.jsx';

const STATE_WORD = { available: 'On the server', downloading: 'Downloading', requested: 'Requested', none: 'Not here yet' };

// Request, Notify me, or where the picked formats stand.
export function BookAction({ book, formats, busy, onRequest, className = 'h-10 w-36', card = false }) {
  const st = standing(book, formats);
  const look = card ? 'btn-card' : 'btn';
  if (st === 'none') {
    const open = formats.filter((f) => book.formats.some((x) => x.format === f && x.state === 'none'));
    const word = open.length === 2 ? 'both' : FORMAT_LABEL[open[0]].toLowerCase();
    return (
      <button className={`${look} ${className}`} disabled={busy} aria-label={`Request ${book.title}, ${word}`} onClick={() => onRequest(book)}>
        Request {word}
      </button>
    );
  }
  if (st === 'joinable') {
    return (
      <button className={`${look} ${className}`} disabled={busy} aria-label={`Notify me about ${book.title}`} onClick={() => onRequest(book)}>
        Notify me
      </button>
    );
  }
  return <Status className={className}>{STANDING_WORD[st]}</Status>;
}

function Details({ provider, id }) {
  const [book, setBook] = useState(null);
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);
  const [whole, setWhole] = useState(null); // its whole series, once it's known
  // Both to start, or the one format still missing; once picked, the pick stays.
  const [picked, setPicked] = useState(null);
  const choice = picked ?? (book ? startChoice(book) : 'both');

  const load = useCallback(async () => {
    try {
      setBook(await api(`/book/${encodeURIComponent(provider)}/${encodeURIComponent(id)}`));
      setError(null);
    } catch (err) {
      setError(err.message);
    }
  }, [provider, id]);

  useEffect(() => {
    load();
  }, [load]);

  const seriesId = book?.series_id;
  useEffect(() => {
    if (!seriesId) return undefined;
    let live = true;
    api(`/series/${seriesId}`).then((s) => live && setWhole(s), () => {});
    return () => {
      live = false;
    };
  }, [seriesId]);

  const pick = setPicked;

  const request = async (b) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const body = { kind: 'book', provider: b.provider, foreign_id: b.foreign_id, formats: formatsFor(choice) };
      setNotice(requestedNotice(await api('/requests', { method: 'POST', body })));
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  if (!book) {
    return (
      <div className="space-y-4">
        <BackButton />
        {error ? <p role="alert" className="text-sm text-red-400">{error}</p> : <p className="text-sm text-zinc-400">Loading…</p>}
      </div>
    );
  }
  const series = seriesLine(book);
  const facts = [book.year, book.pages && `${book.pages} pages`, book.publisher].filter(Boolean);
  return (
    <article className="space-y-6">
      <BackButton />
      <div className="grid grid-cols-[7rem_minmax(0,1fr)] gap-x-4 gap-y-4 sm:grid-cols-[10rem_minmax(0,1fr)] md:grid-cols-[12rem_minmax(0,1fr)] md:gap-x-6 xl:grid-cols-[15rem_minmax(0,1fr)] xl:gap-x-8">
        <div className="md:row-span-2">
          <BigPicture src={book.poster} alt={`Cover of ${book.title}`} />
        </div>
        <div className="min-w-0 space-y-1">
          <h1 className="text-2xl font-semibold leading-tight">{book.title}</h1>
          {book.authors.length > 0 && (
            <p className="text-zinc-300">
              by{' '}
              {book.authors.map((a, i) => (
                <span key={a}>
                  {i > 0 && ', '}
                  <Link to={authorPath(a)} className="text-amber-300 hover:underline">{a}</Link>
                </span>
              ))}
            </p>
          )}
          {series && (
            <p className="text-sm text-zinc-400">
              {book.series_id ? (
                <Link to={seriesPath(book.series_id, choice)} className="text-amber-300 hover:underline">{inSeries(book, whole) || series}</Link>
              ) : book.authors.length ? (
                <Link to={authorPath(book.authors[0])} className="hover:underline">{series}</Link>
              ) : series}
            </p>
          )}
          {facts.length > 0 && <p className="text-sm text-zinc-500">{facts.join(' · ')}</p>}
        </div>
        <div className="col-span-2 space-y-4 md:col-span-1 md:col-start-2">
          <p className="text-sm text-zinc-400">
            {book.formats.map((f) => `${FORMAT_LABEL[f.format]}: ${STATE_WORD[f.state] || f.state}`).join(' · ')}
          </p>
          {lookingLines(book.searches, true).map((line) => <p key={line} className="text-sm text-zinc-400">{line}</p>)}
          <div className="flex flex-wrap items-center gap-3">
            <FormatChoice value={choice} onChange={pick} disabled={busy} />
            <BookAction book={book} formats={formatsFor(choice)} busy={busy} onRequest={request} />
          </div>
          {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
          {notice && <p role="status" className="text-sm text-emerald-400">{notice}</p>}
          <div className="flex flex-wrap gap-2">
            <ReportButton item={{ kind: 'book', ...book }} />
          </div>
          <Bio text={book.overview} />
        </div>
      </div>
    </article>
  );
}

export default function BookPage() {
  const { provider, id } = useParams();
  return <Details key={`${provider}/${id}`} provider={provider} id={id} />;
}
