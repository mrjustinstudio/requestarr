import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router';
import { api } from '../api.js';
import { AskForBook } from '../components/AskForBook.jsx';
import { BookCard } from '../components/BookCard.jsx';
import { KindIcon } from '../components/KindIcon.jsx';
import { RecentSearches } from '../components/RecentSearches.jsx';
import { ReportProblem } from '../components/ReportProblem.jsx';
import { SeriesCards } from '../components/SeriesCards.jsx';
import { GreyCards, SearchButton, SearchSays } from '../components/Searching.jsx';
import { onServer } from '../problems.js';
import { emptyBefore, useRecent } from '../recent.js';
import { bulkNotice } from '../books.js';
import { onceShown } from '../searching.js';
import { useSeries } from '../useSeries.js';
import { JOIN_HINT, canTick, requestedNotice, titlePath } from '../kinds.js';
import { ComicAction } from './Comic.jsx';
import { comicBody, runLine } from '../comics.js';

const STATE_LABEL = { available: 'On the server', requested: 'Requested', downloading: 'Downloading', none: '' };
const TABS = [
  ['movie', 'Movies', 'Find a movie'],
  ['tv', 'TV', 'Find a TV show'],
  ['book', 'Books', 'Find a book or author'],
  ['game', 'Games', 'Find a game'],
  ['comic', 'Comics', 'Find a comic series'],
  ['person', 'People', 'Find an actor, director or writer'],
];

// The line under a result's title, as on Discover's cards.
function searchLine(item) {
  const parts =
    item.kind === 'book'
      ? [item.author ? `by ${item.author}` : null, item.year]
      : item.kind === 'game'
        ? [item.platform_name, item.year]
        : item.kind === 'comic'
          ? [runLine(item), item.followed ? 'Followed' : null]
          : [item.year];
  if (item.joinable && item.state !== 'none') parts.push('Requested');
  return parts.filter(Boolean).join(' · ');
}

// The button, or what's already true, at the bottom of a card. Shows and
// books are asked for in their picker, so only their state shows here when
// nothing can be picked.
function MainAction({ item, busy, onRequest }) {
  const pill = (word) => (
    <span className="flex h-10 min-w-0 flex-1 items-center justify-center rounded-md bg-zinc-800 text-sm font-medium text-zinc-400">
      {word}
    </span>
  );
  if (item.kind === 'comic') return <ComicAction item={item} busy={busy} onRequest={onRequest} className="h-10 min-w-0 flex-1" />;
  if (item.kind === 'tv' || item.kind === 'book') {
    const parts = item.kind === 'tv' ? item.seasons : item.formats;
    if (parts.some(canTick) || !STATE_LABEL[item.state]) return null;
    return pill(STATE_LABEL[item.state]);
  }
  if (item.state === 'none') {
    if (item.provider === null) return null;
    return <button className="btn-card h-10 min-w-0 flex-1" disabled={busy} onClick={() => onRequest(item)}>Request</button>;
  }
  if (item.joinable) {
    return (
      <button className="btn-card h-10 min-w-0 flex-1" disabled={busy} aria-label={`Notify me about ${item.title}`}
        onClick={() => onRequest(item)}>
        Notify me
      </button>
    );
  }
  return pill(STATE_LABEL[item.state] || 'Requested');
}

function Poster({ src, title }) {
  if (!src) return <div className="aspect-[2/3] w-20 shrink-0 rounded-sm bg-zinc-800" aria-hidden="true" />;
  return <img src={src} alt="" title={title} loading="lazy" className="aspect-[2/3] w-20 shrink-0 rounded-sm object-cover" />;
}

// Seasons on the server or already yours show ticked and can't change;
// one someone else asked for can be ticked to join their request.
export function SeasonPicker({ item, onRequest, busy, kindIcon = false }) {
  const open = item.seasons.filter((s) => s.state === 'none').map((s) => s.number);
  const [picked, setPicked] = useState(open);
  const toggle = (n) => setPicked((p) => (p.includes(n) ? p.filter((x) => x !== n) : [...p, n].sort((a, b) => a - b)));
  if (!item.seasons.some(canTick)) return null;
  const fresh = picked.filter((n) => open.includes(n));
  return (
    <div className="mt-2 space-y-2">
      <div className="flex flex-wrap gap-2 text-xs">
        {item.seasons.map((s) => (
          <label key={s.number} className={`flex items-center gap-1 rounded-sm border px-2 py-1 ${canTick(s) ? 'border-zinc-700' : 'border-zinc-800 text-zinc-500'}`}>
            <input type="checkbox" disabled={!canTick(s) || busy} checked={canTick(s) ? picked.includes(s.number) : true}
              onChange={() => toggle(s.number)} aria-label={`Season ${s.number}`} />
            Season {s.number}
            {s.state !== 'none' && ` · ${STATE_LABEL[s.state]}`}
          </label>
        ))}
      </div>
      {item.seasons.some((s) => s.joinable) && <p className="text-xs text-zinc-500">{JOIN_HINT}</p>}
      <div className="flex items-center gap-2">
        {kindIcon && <KindIcon kinds={['tv']} />}
        <button className="btn" disabled={busy || picked.length === 0} onClick={() => onRequest(item, { seasons: picked })}>
          {fresh.length === 0 && picked.length > 0 ? 'Notify me' : `Request ${fresh.length === 1 ? 'season' : `${fresh.length} seasons`}`}
        </button>
      </div>
    </div>
  );
}

function bodyFor(item, extra) {
  if (item.kind === 'movie') return { kind: 'movie', tmdb_id: item.tmdb_id };
  if (item.kind === 'tv') return { kind: 'tv', tvdb_id: item.tvdb_id, seasons: extra.seasons };
  if (item.kind === 'book') {
    return { kind: 'book', provider: item.provider, foreign_id: item.foreign_id, formats: extra.formats };
  }
  if (item.kind === 'comic') return comicBody(item);
  return { kind: 'game', provider: item.provider, foreign_id: item.foreign_id, platform: item.platform };
}

// What the server needs to find something that's on the server, or null
// when it isn't there (or, for a game only Arcadarr knows, can't be named).

function keyOf(item) {
  if (item.kind === 'person') return `person-${item.id}`;
  if (item.kind === 'movie') return `movie-${item.tmdb_id}`;
  if (item.kind === 'tv') return `tv-${item.tvdb_id}`;
  if (item.kind === 'game') return `game-${item.provider}-${item.foreign_id}-${item.platform}-${item.title}`;
  if (item.kind === 'comic') return `comic-${item.target}`;
  return `book-${item.provider}-${item.foreign_id}`;
}

// A person found: photo, name and what they're known for, opening their page.
function PersonResult({ p }) {
  return (
    <li className="card flex gap-4">
      <Link to={`/person/${p.id}`} aria-label={`Open ${p.name}`} className="shrink-0">
        <Poster src={p.photo} title={p.name} />
      </Link>
      <div className="min-w-0 flex-1">
        <h3 className="line-clamp-2 font-medium">
          <Link to={`/person/${p.id}`} className="hover:underline">{p.name}</Link>
        </h3>
        {p.known_for && <p className="h-5 truncate text-sm leading-5 text-zinc-500">{p.known_for}</p>}
        {p.known_titles.length > 0 && <p className="mt-1 line-clamp-2 text-sm text-zinc-400">{p.known_titles.join(', ')}</p>}
      </div>
    </li>
  );
}

// The server's address for a search. It keeps each one in your recent
// searches, unless told it's only the same results being read again.
function searchPath({ kind, words, platform }) {
  let path = `/search?kind=${kind}&q=${encodeURIComponent(words.trim())}`;
  if (kind === 'game' && platform) path += `&platform=${encodeURIComponent(platform)}`;
  return path;
}

export default function Search() {
  const [kind, setKind] = useState('movie');
  const [q, setQ] = useState('');
  const [platform, setPlatform] = useState('');
  const [platforms, setPlatforms] = useState(null);
  const [results, setResults] = useState(null);
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);
  const [reporting, setReporting] = useState(null);
  const [searching, setSearching] = useState(null); // the search that's running
  const [asked, setAsked] = useState(''); // the words last searched for
  const turn = useRef(0);
  const shown = useRef(null); // the search the results belong to
  const [before, setBefore] = useState(null); // "You searched for this yesterday…"
  const showRecent = q.trim() === '' && !searching && !results;
  const recent = useRecent(showRecent);
  const series = useSeries();

  useEffect(() => {
    if (kind !== 'game' || platforms !== null) return;
    api('/search/platforms')
      .then(setPlatforms)
      .catch(() => setPlatforms([]));
  }, [kind, platforms]);

  const path = searchPath({ kind, words: q, platform });

  // Every search gets the next number; an answer that comes back after a
  // newer search has started (or another kind was picked) is dropped.
  const start = (what) => {
    const path = searchPath(what);
    if (what.words.trim().length < 2 || searching === path) return;
    const mine = ++turn.current;
    const began = Date.now();
    setSearching(path);
    setAsked(what.words);
    setBefore(emptyBefore(recent.rows, what));
    setResults(null);
    setError(null);
    setNotice(null);
    setReporting(null);
    if (what.kind === 'book') series.look(what.words);
    else series.clear();
    const done = (found, problem) => onceShown(began, () => {
      if (mine !== turn.current) return;
      shown.current = path;
      setSearching(null);
      setResults(found);
      setError(problem);
      recent.load();
    });
    api(path).then((found) => done(found, null), (err) => done(null, err.message));
  };

  const run = (e) => {
    e.preventDefault();
    start({ kind, words: q, platform });
  };

  const again = (r) => {
    setKind(r.kind);
    setQ(r.words);
    setPlatform(r.platform || '');
    start({ kind: r.kind, words: r.words, platform: r.platform || '' });
  };

  // "Nothing found" and errors go as soon as the words change, so they never
  // look like the answer to the new ones. An emptied box starts over, with the
  // recent searches under it.
  const type = (words) => {
    setQ(words);
    if (searching) return;
    setError(null);
    setBefore(null);
    if (!words.trim() || (results?.length === 0 && !series.found.length)) setResults(null);
  };

  const pickKind = (k) => {
    if (k === kind) return;
    turn.current += 1;
    setSearching(null);
    series.clear();
    setKind(k);
    setResults(null);
    setError(null);
    setNotice(null);
    setBefore(null);
  };

  // After asking, the same results come back with where each one stands now.
  const ask = async (path, body, words) => {
    const mine = turn.current;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      setNotice(words(await api(path, { method: 'POST', body })));
      if (mine !== turn.current) return;
      series.again();
      const fresh = await api(`${shown.current}&keep=false`);
      if (mine === turn.current) setResults(fresh);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const request = (item, extra = {}) => ask('/requests', bodyFor(item, extra), requestedNotice);
  const requestSeries = (list, formats, s) => ask(
    '/requests/books',
    { items: list.map((b) => ({ provider: b.provider, foreign_id: b.foreign_id })), formats, series: s.id },
    bulkNotice,
  );

  // A search found nothing only once the series have answered too.
  const found = results && (results.length + series.found.length || (series.looking ? undefined : 0));

  const placeholder = TABS.find(([k]) => k === kind)[2];

  return (
    <div className="space-y-4">
      <form onSubmit={run} className="card flex max-w-5xl flex-wrap items-center gap-2">
        <div className="grid w-full grid-cols-3 rounded-md border border-zinc-700 p-0.5 text-sm sm:flex sm:w-auto" role="group" aria-label="What to search">
          {TABS.map(([k, label]) => (
            <button key={k} type="button" aria-pressed={kind === k}
              className={`rounded-sm px-3 py-1 ${kind === k ? 'bg-zinc-700 text-amber-400' : 'text-zinc-300'}`}
              onClick={() => pickKind(k)}>
              {label}
            </button>
          ))}
        </div>
        {kind === 'game' && platforms && platforms.length > 0 && (
          <select className="field w-auto" aria-label="Platform" value={platform} onChange={(e) => setPlatform(e.target.value)}>
            <option value="">All platforms</option>
            {platforms.map((p) => <option key={p.slug} value={p.slug}>{p.name}</option>)}
          </select>
        )}
        <input className="field min-w-0 flex-1" placeholder={placeholder}
          aria-label="Search" value={q} onChange={(e) => type(e.target.value)} />
        <SearchButton searching={searching === path} disabled={q.trim().length < 2} />
      </form>
      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      {notice && <p role="status" className="text-sm text-emerald-400">{notice}</p>}
      {before && !results?.length && <p role="status" className="text-sm text-zinc-300">{before}</p>}
      {showRecent && <RecentSearches rows={recent.rows} onPick={again} onRemove={recent.remove} onClear={recent.clear} />}
      <div className="@container">
      <SearchSays searching={searching} found={found ?? undefined} words={asked} />
      {searching && <GreyCards kind={kind} />}
      {results && kind === 'book' && (
        <SeriesCards looking={series.looking} found={series.found} limit={series.limit} busy={busy} onRequest={requestSeries} />
      )}
      <ul className="grid gap-3 @2xl:grid-cols-2 @7xl:grid-cols-3">
        {results && results.map((item) => item.kind === 'person' ? <PersonResult key={keyOf(item)} p={item} /> : item.kind === 'book' ? (
          <BookCard key={keyOf(item)} item={item} busy={busy} onRequest={request}
            actions={onServer(item) && reporting !== keyOf(item) ? (
              <button className="btn-quiet h-10 flex-1" aria-label={`Report a problem with ${item.title}`}
                onClick={() => { setReporting(keyOf(item)); setNotice(null); }}>
                Report
              </button>
            ) : null}
            below={onServer(item) && reporting === keyOf(item) ? (
              <ReportProblem kind={item.kind} title={item.title} target={onServer(item)}
                onCancel={() => setReporting(null)}
                onDone={() => { setReporting(null); setNotice('Thanks. An admin will look at it.'); }} />
            ) : null} />
        ) : (
          <li key={keyOf(item)} className="card flex gap-4">
            {titlePath(item) ? (
              <Link to={titlePath(item)} aria-label={`Open ${item.title}`} className="shrink-0">
                <Poster src={item.poster} title={item.title} />
              </Link>
            ) : (
              <Poster src={item.poster} title={item.title} />
            )}
            <div className="min-w-0 flex-1">
              <h3 className="line-clamp-2 font-medium">
                {titlePath(item) ? <Link to={titlePath(item)} className="hover:underline">{item.title}</Link> : item.title}
              </h3>
              <p className="h-5 truncate text-sm leading-5 text-zinc-500">{searchLine(item)}</p>
              {(item.overview || item.deck) && <p className="mt-1 line-clamp-3 text-sm text-zinc-400">{item.overview || item.deck}</p>}
              {/* A show's seasons have their own Request; the TV icon goes beside it. */}
              {item.kind === 'tv' && <SeasonPicker item={item} busy={busy} onRequest={request} kindIcon />}
              {/* The Request bar: what it is, then Request (or where it stands) and Report sharing the rest, as on book cards. */}
              <div className="mt-3 flex items-center gap-2 empty:hidden">
                {!(item.kind === 'tv' && item.seasons.some(canTick)) && <KindIcon kinds={[item.kind]} />}
                <MainAction item={item} busy={busy} onRequest={request} />
                {onServer(item) && reporting !== keyOf(item) && (
                  <button className="btn-quiet h-10 min-w-0 flex-1" aria-label={`Report a problem with ${item.title}`}
                    onClick={() => { setReporting(keyOf(item)); setNotice(null); }}>
                    Report
                  </button>
                )}
              </div>
              {onServer(item) && reporting === keyOf(item) && (
                <ReportProblem kind={item.kind} title={item.title} target={onServer(item)}
                  onCancel={() => setReporting(null)}
                  onDone={() => { setReporting(null); setNotice('Thanks. An admin will look at it.'); }} />
              )}
            </div>
          </li>
        ))}
      </ul>
      {results && kind === 'book' && (
        <div className="mt-4"><AskForBook words={asked.trim()} onDone={(said) => { setNotice(said); setError(null); window.scrollTo?.({ top: 0 }); }} /></div>
      )}
      </div>
    </div>
  );
}
