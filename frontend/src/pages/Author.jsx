import { useCallback, useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router';
import { api } from '../api.js';
import { requestedNotice, titlePath } from '../kinds.js';
import { STANDING_WORD, bulkNotice, formatWords, formatsFor, saveChoice, savedChoice, standing } from '../books.js';
import FormatChoice from '../components/FormatChoice.jsx';
import { BackButton, BigPicture, Status } from './Title.jsx';
import { Bio } from './Person.jsx';
import { BookAction } from './Book.jsx';
import RequestOptions from '../components/RequestOptions.jsx';
import { NO_OPTIONS, optionsBody, pickedName } from '../requestOptions.js';
import { PosterGrid } from '../components/Posters.jsx';
import { t, tp } from '../i18n.js';
import { LoadingLines, PageFailed } from '../components/PageStates.jsx';
import { imageSrc } from '../pictures.js';

const SOURCE = { hardcover: 'Hardcover', google_books: 'Google Books', open_library: 'Open Library' };
const ASKABLE = new Set(['none', 'joinable']);
const keyOf = (b) => `${b.provider}:${b.foreign_id}`;
// Only a book with a picked format that's missing can be ticked: what's on
// the server or already asked for shows as such.
const tickable = (b, formats) => standing(b, formats) === 'none';

function lifeLine(p) {
  if (p.born_year && p.death_year) return `${p.born_year}–${p.death_year}`;
  if (p.born_year) return t('Born {year}', { year: p.born_year });
  return null;
}

function number(n) {
  return Number.isInteger(n) ? n : n.toFixed(1).replace(/\.0$/, '');
}

function Cover({ book }) {
  return book.poster ? (
    <img src={imageSrc(book.poster)} alt="" loading="lazy" className="aspect-[2/3] w-full rounded-sm object-cover" />
  ) : (
    <div className="flex aspect-[2/3] w-full items-center justify-center overflow-hidden rounded-sm bg-zinc-800 p-2 text-center text-xs wrap-anywhere text-zinc-500" aria-hidden="true">
      {book.title}
    </div>
  );
}

// One book: cover and title open its page; the bottom is Request, Notify me
// or where it stands in the picked formats. While selecting, the cover and
// title tick it instead (when it's missing). ``line`` goes under the title
// in place of the year or its number.
export function BookCard({ book, formats, busy, onRequest, inSeries, selecting, checked, onToggle, line: said }) {
  const to = titlePath(book);
  const line = said ?? (inSeries && book.series_position != null ? t('Book {n}', { n: number(book.series_position) }) : book.year);
  if (selecting) {
    const can = tickable(book, formats);
    const st = standing(book, formats);
    return (
      <li className="flex min-w-0 flex-col gap-1">
        <label className={`relative block ${can ? 'cursor-pointer' : 'cursor-not-allowed'}`}>
          <div className={`rounded-sm ${checked ? 'ring-2 ring-amber-400' : ''} ${can ? '' : 'opacity-40'}`}>
            <Cover book={book} />
          </div>
          <input
            type="checkbox"
            className="absolute left-1.5 top-1.5 h-6 w-6 accent-amber-500"
            checked={checked}
            disabled={!can || busy}
            onChange={() => onToggle(book)}
            aria-label={t('Select {title}', { title: book.title })}
          />
          <div className="mt-1 line-clamp-2 h-10 text-sm leading-5" title={book.title}>{book.title}</div>
        </label>
        <div className="h-4 truncate text-xs leading-4 text-zinc-500">{line || ''}</div>
        <div className="mt-auto">
          <Status className="h-10 w-full">{can ? (checked ? t('Selected') : book.out === false ? t('Not out yet') : t('Not here yet')) : STANDING_WORD[st] || t('Requested')}</Status>
        </div>
      </li>
    );
  }
  return (
    <li className="flex min-w-0 flex-col gap-1">
      <Link to={to} className="group block">
        <Cover book={book} />
        <div className="mt-1 line-clamp-2 h-10 text-sm leading-5 group-hover:underline" title={book.title}>{book.title}</div>
      </Link>
      <div className="h-4 truncate text-xs leading-4 text-zinc-500">{line || ''}</div>
      <div className="mt-auto">
        <BookAction book={book} formats={formats} busy={busy} onRequest={onRequest} className="poster-btn h-10 w-full" card />
      </div>
    </li>
  );
}

// "Request all (12)" or "Request series (3)", then a yes before asking.
function BulkButton({ word, label, books, formats, busy, onRun }) {
  const [confirming, setConfirming] = useState(false);
  const missing = books.filter((b) => standing(b, formats) === 'none');
  if (missing.length === 0) return null;
  const items = books.filter((b) => ASKABLE.has(standing(b, formats)));
  if (confirming) {
    return (
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <span>
          {tp(missing.length, 'Request {n} book as {formats}?', 'Request {n} books as {formats}?', { formats: formatWords(formats) })}
        </span>
        <button className="btn h-10" disabled={busy} onClick={() => { setConfirming(false); onRun(items); }}>
          {t('Yes, request {n}', { n: missing.length })}
        </button>
        <button className="btn-quiet h-10" onClick={() => setConfirming(false)}>{t('Cancel')}</button>
      </div>
    );
  }
  return (
    <button className="btn h-10" disabled={busy} aria-label={`${label} (${missing.length})`} onClick={() => setConfirming(true)}>
      {word} ({missing.length})
    </button>
  );
}

// While selecting, a series' "Select series (3)", the other books' "Select
// all (3)", or "Clear".
export function GroupPick({ name, books, formats, picked, busy, onSet, series = false }) {
  const can = books.filter((b) => tickable(b, formats));
  if (can.length === 0) return null;
  const allOn = can.every((b) => picked.has(keyOf(b)));
  const word = allOn ? t('Clear') : series ? t('Select series ({n})', { n: can.length }) : t('Select all ({n})', { n: can.length });
  return (
    <button className="btn-quiet h-10" disabled={busy} aria-label={t('{action} in {name}', { action: word, name })} onClick={() => onSet(can, !allOn)}>
      {word}
    </button>
  );
}

// Which series to show: all of them, one, or the other books.
function SeriesFilter({ options, value, onChange }) {
  return (
    <div role="group" aria-label={t('Show series')} className="flex flex-wrap items-center gap-2">
      <span className="text-sm text-zinc-400">{t('Series:')}</span>
      {options.map(([k, word]) => (
        <button
          key={k}
          type="button"
          aria-pressed={value === k}
          onClick={() => onChange(k)}
          className={`min-h-[40px] rounded-full border px-3 text-sm ${
            value === k ? 'border-amber-400 bg-amber-500/10 text-amber-300' : 'border-zinc-700 text-zinc-300 hover:bg-zinc-800'
          }`}>
          {word}
        </button>
      ))}
    </div>
  );
}

function Details({ name }) {
  const [page, setPage] = useState(null);
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);
  const [choice, setChoice] = useState(savedChoice);
  const [onlyMissing, setOnlyMissing] = useState(false);
  const [selecting, setSelecting] = useState(false);
  const [picked, setPicked] = useState(() => new Set());
  const [only, setOnly] = useState('all');
  // Request options for Request all, Request series and Request selected.
  const [options, setOptions] = useState(NO_OPTIONS);
  const [people, setPeople] = useState(null);
  const formats = formatsFor(choice);

  const load = useCallback(async () => {
    try {
      setPage(await api(`/author?name=${encodeURIComponent(name)}`));
      setError(null);
    } catch (err) {
      setError(err.message);
    }
  }, [name]);

  useEffect(() => {
    load();
  }, [load]);

  const pick = (c) => {
    setChoice(c);
    saveChoice(c);
  };

  const act = async (fn) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      setNotice(await fn());
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const requestOne = (b) =>
    act(async () =>
      requestedNotice(
        await api('/requests', { method: 'POST', body: { kind: 'book', provider: b.provider, foreign_id: b.foreign_id, formats } }),
      ),
    );

  const askFor = async (list) =>
    bulkNotice(
      await api('/requests/books', {
        method: 'POST',
        body: { items: list.map((b) => ({ provider: b.provider, foreign_id: b.foreign_id })), formats, ...optionsBody(options) },
      }),
      pickedName(people, options),
    );

  const requestMany = (list) => act(() => askFor(list));

  const stopSelecting = () => {
    setSelecting(false);
    setPicked(new Set());
  };

  const toggle = (b) =>
    setPicked((was) => {
      const next = new Set(was);
      if (next.has(keyOf(b))) next.delete(keyOf(b));
      else next.add(keyOf(b));
      return next;
    });

  const setMany = (list, on) =>
    setPicked((was) => {
      const next = new Set(was);
      for (const b of list) {
        if (on) next.add(keyOf(b));
        else next.delete(keyOf(b));
      }
      return next;
    });

  if (!page) {
    return (
      <div className="space-y-4">
        <BackButton />
        {error ? <PageFailed message={error} onRetry={load} /> : <LoadingLines label={t("Loading {name}'s books…", { name })} count={4} />}
      </div>
    );
  }
  const shown = (list) => (onlyMissing ? list.filter((b) => ASKABLE.has(standing(b, formats))) : list);
  const all = [...page.series.flatMap((s) => s.books), ...page.books];
  const otherName = page.series.length ? t('Other books') : t('Books');
  const seriesOptions = [
    ['all', t('All')],
    ...page.series.map((s) => [`s:${s.name}`, `${s.name} (${s.books.length})`]),
    ...(page.books.length ? [['other', `${otherName} (${page.books.length})`]] : []),
  ];
  const showing = seriesOptions.some(([k]) => k === only) ? only : 'all';
  const showSeries = (s) => showing === 'all' || showing === `s:${s.name}`;
  // Ticked books still missing in the formats picked now.
  const chosen = all.filter((b) => picked.has(keyOf(b)) && tickable(b, formats));
  const requestChosen = () =>
    act(async () => {
      const said = await askFor(chosen);
      stopSelecting();
      return said;
    });
  const card = (b, inSeries) => (
    <BookCard
      key={keyOf(b)}
      book={b}
      formats={formats}
      busy={busy}
      onRequest={requestOne}
      inSeries={inSeries}
      selecting={selecting}
      checked={picked.has(keyOf(b))}
      onToggle={toggle}
    />
  );
  const life = lifeLine(page);
  return (
    <article className="space-y-8">
      <BackButton />
      <div className="grid grid-cols-[7rem_minmax(0,1fr)] gap-x-4 gap-y-4 sm:grid-cols-[10rem_minmax(0,1fr)] md:grid-cols-[12rem_minmax(0,1fr)] md:gap-x-6 xl:grid-cols-[15rem_minmax(0,1fr)] xl:gap-x-8">
        <div className="md:row-span-2">
          <BigPicture src={page.photo} alt={t('Photo of {name}', { name: page.name })} />
        </div>
        <div className="min-w-0 space-y-1">
          <h1 className="text-2xl font-semibold leading-tight">{page.name}</h1>
          {life && <p className="text-sm text-zinc-400">{life}</p>}
          <p className="text-sm text-zinc-400">
            {tp(page.total, '{n} book', '{n} books')}
            {page.series.length > 0 && ` · ${tp(page.series.length, '{n} series', '{n} series')}`}
          </p>
        </div>
        <div className="col-span-2 space-y-4 md:col-span-1 md:col-start-2">
          <Bio text={page.bio} />
        </div>
      </div>
      {page.total === 0 ? (
        <p className="text-sm text-zinc-400">{t('Bindarr found no books by {name}.', { name: page.name })}</p>
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-4">
            <FormatChoice value={choice} onChange={pick} disabled={busy} />
            {!selecting && (
              <BulkButton word={t('Request all')} label={t("Request all of {name}'s books", { name: page.name })} books={all} formats={formats} busy={busy} onRun={requestMany} />
            )}
            {!selecting && all.some((b) => tickable(b, formats)) && (
              <button
                className="btn-quiet h-10"
                disabled={busy}
                onClick={() => {
                  setSelecting(true);
                  setNotice(null);
                }}>
                {t('Select')}
              </button>
            )}
            <label className="flex min-h-[44px] items-center gap-2 text-sm">
              <input type="checkbox" role="switch" checked={onlyMissing} onChange={(e) => setOnlyMissing(e.target.checked)} />
              {t('Only missing')}
            </label>
          </div>
          {all.some((b) => ASKABLE.has(standing(b, formats))) && (
            <RequestOptions item={{ kind: 'book' }} value={options} onChange={setOptions} people={people} onPeople={setPeople} />
          )}
          {page.series.length > 0 && seriesOptions.length > 2 && (
            <SeriesFilter options={seriesOptions} value={showing} onChange={setOnly} />
          )}
          {selecting && <p className="text-sm text-zinc-400">{t('Tick the books you want, then Request selected at the bottom.')}</p>}
          {!page.series_known && (
            <p className="text-xs text-zinc-500">{t("Bindarr's book source doesn't say which books make up a series, so they're all listed together.")}</p>
          )}
          {page.series.filter(showSeries).map((s) => (
            <section key={s.name} aria-label={s.name}>
              <div className="mb-3 flex flex-wrap items-center gap-3">
                <h2 className="text-lg font-medium">
                  {s.name} <span className="text-sm font-normal text-zinc-500">({s.books.length})</span>
                </h2>
                {selecting ? (
                  <GroupPick name={s.name} books={s.books} formats={formats} picked={picked} busy={busy} onSet={setMany} series />
                ) : (
                  <BulkButton word={t('Request series')} label={t('Request the {name} series', { name: s.name })} books={s.books} formats={formats} busy={busy} onRun={requestMany} />
                )}
              </div>
              {shown(s.books).length === 0 ? (
                <p className="text-sm text-zinc-500">{t('Nothing missing here.')}</p>
              ) : (
                <PosterGrid>{shown(s.books).map((b) => card(b, true))}</PosterGrid>
              )}
            </section>
          ))}
          {page.books.length > 0 && (showing === 'all' || showing === 'other') && (
            <section aria-label={otherName}>
              <div className="mb-3 flex flex-wrap items-center gap-3">
                <h2 className="text-lg font-medium">
                  {otherName} <span className="text-sm font-normal text-zinc-500">({page.books.length})</span>
                </h2>
                {selecting && (
                  <GroupPick
                    name={otherName}
                    books={page.books}
                    formats={formats}
                    picked={picked}
                    busy={busy}
                    onSet={setMany}
                  />
                )}
              </div>
              {shown(page.books).length === 0 ? (
                <p className="text-sm text-zinc-500">{t('Nothing missing here.')}</p>
              ) : (
                <PosterGrid>{shown(page.books).map((b) => card(b, false))}</PosterGrid>
              )}
            </section>
          )}
        </>
      )}
      {(selecting || error || notice) && (
        <div className="sticky bottom-3 z-10 space-y-3 rounded-lg border border-zinc-700 bg-zinc-900/95 p-3 shadow-lg backdrop-blur">
          {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
          {notice && <p role="status" className="text-sm text-emerald-400">{notice}</p>}
          <div className="flex flex-wrap items-center gap-3">
            {selecting ? (
              <>
                <span className="text-sm">{tp(chosen.length, '{n} book selected', '{n} books selected')}</span>
                <button className="btn h-10" disabled={busy || chosen.length === 0} onClick={requestChosen}>
                  {t('Request selected ({n})', { n: chosen.length })}
                </button>
                <button className="btn-quiet h-10" onClick={stopSelecting}>{t('Cancel')}</button>
              </>
            ) : (
              <button
                className="btn-quiet h-10"
                onClick={() => {
                  setError(null);
                  setNotice(null);
                }}>
                {t('OK')}
              </button>
            )}
          </div>
        </div>
      )}
      {page.source && <p className="text-xs text-zinc-500">{t('Books come from {source}, through Bindarr.', { source: SOURCE[page.source] || page.source })}</p>}
    </article>
  );
}

export default function AuthorPage() {
  const [params] = useSearchParams();
  const name = (params.get('name') || '').trim();
  if (name.length < 2) {
    return (
      <div className="space-y-4">
        <BackButton />
        <p className="text-sm text-zinc-400">{t("Which author? Open one from a book's page.")}</p>
      </div>
    );
  }
  return <Details key={name} name={name} />;
}
