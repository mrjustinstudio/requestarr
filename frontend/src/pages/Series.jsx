import { useEffect, useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router';
import { api } from '../api.js';
import { FORMAT_CHOICES, bulkNotice, formatsFor, savedChoice, standing } from '../books.js';
import { authorPath } from '../kinds.js';
import { bookCount, bookKey, missing, placeLine, standLine, tooMany } from '../series.js';
import FormatChoice from '../components/FormatChoice.jsx';
import { PosterGrid } from '../components/Posters.jsx';
import { BackButton } from './Title.jsx';
import RequestOptions from '../components/RequestOptions.jsx';
import { NO_OPTIONS, optionsBody, pickedName } from '../requestOptions.js';
import { BookCard, GroupPick } from './Author.jsx';
import { t, tp } from '../i18n.js';
import { PageFailed, TitleLoading } from '../components/PageStates.jsx';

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
  // Request options: admins and request managers can ask for someone else.
  const [options, setOptions] = useState(NO_OPTIONS);
  const [people, setPeople] = useState(null);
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
        {error ? <PageFailed message={error} /> : <TitleLoading tall label={t('Loading the series…')} />}
      </div>
    );
  }

  const all = [...series.books, ...series.extras];
  const can = (b) => standing(b, formats) === 'none';
  const ticked = (b) => can(b) && (touched.get(bookKey(b)) ?? (b.part === 'main' && b.out));
  const chosen = all.filter(ticked);
  // Your own limit doesn't count when asking for someone else.
  const problem = tooMany(chosen, formats, options.for_user_id ? null : series.limit);
  const set = (list, on) => setTouched((was) => new Map([...was, ...list.map((b) => [bookKey(b), on])]));

  const request = async () => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const body = {
        items: chosen.map((b) => ({ provider: b.provider, foreign_id: b.foreign_id })), formats, series: series.id, ...optionsBody(options),
      };
      setNotice(bulkNotice(await api('/requests/books', { method: 'POST', body }), pickedName(people, options)));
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
            <p className="text-zinc-300">{t('by {author}', { author: <Link to={authorPath(series.author)} className="text-amber-300 underline">{series.author}</Link> })}</p>
          )}
          <p className="text-sm text-zinc-400">{bookCount(series.books.length)}: {standLine(series.books, formats)}</p>
        </div>
        <FormatChoice value={choice} onChange={setChoice} disabled={busy} />
        {all.some(can) && (
          <RequestOptions item={{ kind: 'book' }} value={options} onChange={setOptions} people={people} onPeople={setPeople} />
        )}
        <p className="text-sm text-zinc-400">
          {all.some(can)
            ? missing(series.books, formats).length
              ? t('The missing books are ticked. Tick what you want, then Request selected at the bottom.')
              : t('Tick what you want, then Request selected at the bottom.')
            : t('Every book is on the server or requested.')}
        </p>
      </div>
      {group(t('Books in order'), series.books)}
      {group(t('Short stories, companions and box sets'), series.extras)}
      {(all.some(can) || error || notice) && (
        <div className="sticky bottom-3 z-10 space-y-3 rounded-lg border border-zinc-700 bg-zinc-900/95 p-3 shadow-lg backdrop-blur">
          {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
          {notice && <p role="status" className="text-sm text-emerald-400">{notice}</p>}
          {problem && <p className="text-sm text-amber-300">{problem}</p>}
          {all.some(can) && (
            <div className="flex flex-wrap items-center gap-3">
              <span className="text-sm">{tp(chosen.length, '{n} book selected', '{n} books selected')}</span>
              <button className="btn h-10" disabled={busy || chosen.length === 0 || !!problem} onClick={request}>
                {t('Request selected ({n})', { n: chosen.length })}
              </button>
            </div>
          )}
        </div>
      )}
      <p className="text-xs text-zinc-500">{t('Series come from Hardcover, through Bindarr.')}</p>
    </article>
  );
}

export default function SeriesPage() {
  const { id } = useParams();
  const [params] = useSearchParams();
  const as = params.get('as');
  return <Details key={id} id={id} start={FORMAT_CHOICES.some(([k]) => k === as) ? as : savedChoice()} />;
}
