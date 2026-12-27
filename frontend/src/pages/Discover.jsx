import { useCallback, useEffect, useRef, useState } from 'react';
import { Link } from 'react-router';
import { api } from '../api.js';
import { SeasonPicker } from './Search.jsx';
import { BookRequest } from '../components/BookCard.jsx';
import { PosterRow } from '../components/Posters.jsx';
import { requestedNotice, titlePath } from '../kinds.js';

const KINDS = [
  ['movie', 'Movies'],
  ['tv', 'TV'],
  ['book', 'Books'],
];
// Each row is asked for on its own, so Trending shows as soon as it's
// ready instead of waiting for Popular.
const ROWS = ['trending', 'popular'];

function Poster({ src, title }) {
  if (!src) {
    return (
      <div className="flex aspect-[2/3] w-full items-center justify-center rounded-sm bg-zinc-800 p-2 text-center text-xs text-zinc-500" aria-hidden="true">
        {title}
      </div>
    );
  }
  return <img src={src} alt="" loading="lazy" className="aspect-[2/3] w-full rounded-sm object-cover" />;
}

// What sits where a button would: same place and size.
function Status({ children }) {
  return (
    <span className="flex h-10 w-full items-center justify-center rounded-md bg-zinc-800 text-sm font-medium text-zinc-400">
      {children}
    </span>
  );
}

const STATE_WORD = { available: 'On the server', requested: 'Requested', downloading: 'Downloading' };

function notReady(kind, isAdmin) {
  if (kind === 'book') {
    return isAdmin
      ? 'Connect Bindarr on the Settings page to see popular books here.'
      : 'Popular books show up here once an admin connects Bindarr.';
  }
  return isAdmin
    ? 'Add a free TMDB key on the Settings page to see Trending and Popular movies and TV here.'
    : 'Trending and Popular movies and TV show up here once an admin adds a TMDB key.';
}

// Trending and Popular movies, TV or books, minus what's on the server.
// Every card is the same size and its button sits at the bottom, so the
// buttons line up.
export default function Discover({ isAdmin }) {
  const [kind, setKind] = useState('movie');
  const kindNow = useRef(kind);
  useEffect(() => {
    kindNow.current = kind;
  }, [kind]);
  // { shown: kind, ready, rows: { trending: row, popular: row } }
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);
  // What's being picked under a row: { row, item } (item null while loading).
  const [picking, setPicking] = useState(null);

  const load = useCallback(async () => {
    await Promise.all(
      ROWS.map(async (which) => {
        try {
          const got = await api(`/discover?kind=${kind}&row=${which}`);
          if (kindNow.current !== kind) return; // switched meanwhile
          // An older server sends every row; keep the one asked for.
          const row = got.rows.find((r) => r.id === `${which}-${kind}`) || null;
          setData((d) => {
            const base = d && d.shown === kind ? d : { shown: kind, rows: {} };
            return { ...base, ready: got.ready, rows: { ...base.rows, [which]: row } };
          });
          setError(null);
        } catch (err) {
          if (kindNow.current === kind) setError(err.message);
        }
      }),
    );
  }, [kind]);

  useEffect(() => {
    load();
  }, [load]);

  const switchKind = (k) => {
    setKind(k);
    setPicking(null);
    setNotice(null);
    setError(null);
  };

  const say = (req) => setNotice(requestedNotice(req));

  const ask = async (body) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      say(await api('/requests', { method: 'POST', body }));
      setPicking(null);
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const pick = async (row, item) => {
    setError(null);
    setNotice(null);
    if (item.kind === 'book') {
      setPicking({ row: row.id, item });
      return;
    }
    setPicking({ row: row.id, item: null });
    try {
      setPicking({ row: row.id, item: await api(`/search/tv/${item.tvdb_id}`) });
    } catch (err) {
      setPicking(null);
      setError(err.message);
    }
  };

  const shown = data && data.shown === kind ? data : null;
  const rows = shown?.ready ? ROWS.map((which) => shown.rows[which]).filter(Boolean) : [];

  const action = (row, item) => {
    if (item.state === 'available') return <Status>{STATE_WORD.available}</Status>;
    if (item.kind === 'tv') {
      return (
        <button className="btn-card h-10 w-full" disabled={busy} aria-label={`Pick seasons of ${item.title}`}
          onClick={() => pick(row, item)}>
          Request
        </button>
      );
    }
    // Someone else asked for it: Notify me adds you to their request.
    if (item.state !== 'none' && item.joinable) {
      return (
        <button className="btn-card h-10 w-full" disabled={busy} aria-label={`Notify me about ${item.title}`}
          onClick={() => (item.kind === 'book' ? pick(row, item) : ask({ kind: 'movie', tmdb_id: item.tmdb_id }))}>
          Notify me
        </button>
      );
    }
    if (item.state !== 'none') return <Status>{STATE_WORD[item.state] || 'Requested'}</Status>;
    if (item.kind === 'book') {
      return (
        <button className="btn-card h-10 w-full" disabled={busy} aria-label={`Pick formats of ${item.title}`}
          onClick={() => pick(row, item)}>
          Request
        </button>
      );
    }
    return (
      <button className="btn-card h-10 w-full" disabled={busy} aria-label={`Request ${item.title}`}
        onClick={() => ask({ kind: 'movie', tmdb_id: item.tmdb_id })}>
        Request
      </button>
    );
  };

  // Where the page is at least 56rem (896 px) wide, the source line sits
  // beside the tabs instead of under the rows, so when both rows fit the
  // screen the page doesn't scroll. The page's own width, not the
  // window's, so a folded sidebar counts.
  return (
    <div className="@container">
      <div className="grid grid-cols-[minmax(0,1fr)] gap-6 @4xl:grid-cols-[36rem_minmax(0,1fr)] @4xl:items-center">
        <div role="tablist" aria-label="What to discover" className="flex w-full gap-1 rounded-lg border border-zinc-800 bg-zinc-900 p-1 sm:max-w-md lg:max-w-xl">
          {KINDS.map(([k, label]) => (
            <button key={k} role="tab" aria-selected={kind === k} onClick={() => switchKind(k)}
              className={`min-h-[44px] flex-1 rounded-md text-sm font-medium lg:min-h-[48px] lg:text-base ${kind === k ? 'bg-zinc-800 text-amber-300' : 'text-zinc-400 hover:text-zinc-200'}`}>
              {label}
            </button>
          ))}
        </div>
        {error && <p role="alert" className="text-sm text-red-400 @4xl:col-span-2">{error}</p>}
        {notice && <p role="status" className="text-sm text-emerald-400 @4xl:col-span-2">{notice}</p>}
        {shown && !shown.ready && <p className="text-sm text-zinc-400 @4xl:col-span-2">{notReady(kind, isAdmin)}</p>}
        {rows.map((row) => (
          <section key={row.id} aria-label={row.title} className="@4xl:col-span-2">
            <h3 className="mb-2 font-medium">{row.title}</h3>
            {row.error && <p className="text-sm text-zinc-500">Couldn't load this row: {row.error}</p>}
            {!row.error && row.items.length === 0 && (
              <p className="text-sm text-zinc-500">
                {kind === 'book' ? 'Every book here is already on the server.' : 'Everything here is already on the server.'}
              </p>
            )}
            <PosterRow label={row.title}>
              {row.items.map((item) => (
                <li key={`${row.id}-${item.tmdb_id || item.foreign_id}`} className="flex min-w-0 flex-col gap-1">
                  {titlePath(item) ? (
                    <Link to={titlePath(item)} className="group block">
                      <Poster src={item.poster} title={item.title} />
                      <div className="mt-1 line-clamp-2 h-10 text-sm leading-5 group-hover:underline" title={item.title}>{item.title}</div>
                    </Link>
                  ) : (
                    <>
                      <Poster src={item.poster} title={item.title} />
                      <div className="line-clamp-2 h-10 text-sm leading-5" title={item.title}>{item.title}</div>
                    </>
                  )}
                  <div className="h-4 truncate text-xs leading-4 text-zinc-500">
                    {[item.kind === 'book' ? item.author || item.year : item.year, item.joinable && item.state !== 'none' && 'Requested']
                      .filter(Boolean)
                      .join(' · ')}
                  </div>
                  <div className="mt-auto">{action(row, item)}</div>
                </li>
              ))}
            </PosterRow>
            {picking && picking.row === row.id && (
              <div className="card mt-2">
                {!picking.item ? (
                  <p className="text-sm text-zinc-400">Loading seasons…</p>
                ) : (
                  <>
                    <div className="flex items-baseline gap-2">
                      <h4 className="font-medium">{picking.item.title}</h4>
                      <button className="btn-quiet ml-auto" onClick={() => setPicking(null)}>Close</button>
                    </div>
                    {picking.item.kind === 'tv' ? (
                      picking.item.seasons.every((s) => s.state !== 'none' && !s.joinable) ? (
                        <p className="mt-2 text-sm text-zinc-400">Every season is on the server or already requested.</p>
                      ) : (
                        <SeasonPicker item={picking.item} busy={busy}
                          onRequest={(show, extra) => ask({ kind: 'tv', tvdb_id: show.tvdb_id, seasons: extra.seasons })} />
                      )
                    ) : (
                      <BookRequest item={picking.item} busy={busy}
                        onRequest={(book, extra) => ask({ kind: 'book', provider: book.provider, foreign_id: book.foreign_id, formats: extra.formats })} />
                    )}
                  </>
                )}
              </div>
            )}
          </section>
        ))}
        {/* TMDB's terms ask apps that use its API to say so and show its logo,
            smaller than the app's own. The file is TMDB's official logo. */}
        <p className="order-last text-xs text-zinc-500 @4xl:order-none @4xl:col-start-2 @4xl:row-start-1 @4xl:max-w-md @4xl:justify-self-end @4xl:text-right">
          {kind === 'book' ? 'Trending and Popular books come from Open Library.' : (
            <>
              <img src="/tmdb.svg" alt="TMDB" className="mb-1 block h-2.5 w-auto @4xl:ml-auto" />
              Trending and Popular come from TMDB. This product uses the TMDB API but is not endorsed or certified by TMDB.
            </>
          )}
        </p>
      </div>
    </div>
  );
}
