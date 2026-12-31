import { useCallback, useEffect, useRef, useState } from 'react';
import { Link } from 'react-router';
import { api } from '../api.js';
import { SeasonPicker } from './Search.jsx';
import { BookRequest } from '../components/BookCard.jsx';
import { PosterRow } from '../components/Posters.jsx';
import { GreyPosterRow, LoadingLines, StillWorking } from '../components/PageStates.jsx';
import { requestedNotice, titlePath } from '../kinds.js';
import TmdbCredit from '../components/TmdbCredit.jsx';
import StatusBadge, { BadgeProgress } from '../components/StatusBadge.jsx';
import MusicAction from '../components/MusicAction.jsx';
import { albumState } from '../music.js';
import { liveCard, liveIds, useLive } from '../badges.js';
import { NOTHING_SET_UP, tvBody, useReadyKinds } from '../setUp.js';
import { N, labels, t } from '../i18n.js';
import { imageSrc } from '../pictures.js';

const KINDS = [
  ['movie', N('Movies')],
  ['tv', N('TV')],
  ['book', N('Books')],
  ['music', N('Music')],
];
// Each row is asked for on its own, so Trending shows as soon as it's
// ready instead of waiting for Popular. Music has only Popular albums.
const ROWS = ['trending', 'popular'];
// Movies and TV also have Popular anime, when the server does anime its own way.
const rowsOf = (kind) => (kind === 'music' ? ['popular'] : kind === 'book' ? ROWS : [...ROWS, 'anime']);

// The poster, with the status badge at its top left.
function Poster({ src, title, kind, badge }) {
  return (
    <div className="relative">
      {src ? (
        <img src={imageSrc(src)} alt="" loading="lazy" className="aspect-[2/3] w-full rounded-sm object-cover" />
      ) : (
        <div className="flex aspect-[2/3] w-full items-center justify-center overflow-hidden rounded-sm bg-zinc-800 p-2 text-center text-xs wrap-anywhere text-zinc-500" aria-hidden="true">
          {title}
        </div>
      )}
      <StatusBadge kind={kind} badge={badge} over />
    </div>
  );
}

// What sits where a button would: same place and size.
function Status({ children }) {
  return (
    <span className="flex h-10 w-full items-center justify-center rounded-md bg-zinc-800 text-sm font-medium text-zinc-400">
      {children}
    </span>
  );
}

const STATE_WORD = labels({ available: N('On the server'), requested: N('Requested'), downloading: N('Downloading') });

function notReady(kind, isAdmin) {
  if (kind === 'music') {
    return isAdmin
      ? t('Connect Lidarr on the Settings page to see popular albums here.')
      : t('Popular albums show up here once an admin connects Lidarr.');
  }
  if (kind === 'book') {
    return isAdmin
      ? t('Connect Bindarr on the Settings page to see popular books here.')
      : t('Popular books show up here once an admin connects Bindarr.');
  }
  return isAdmin
    ? t('Add a free TMDB key on the Settings page to see Trending and Popular movies and TV here.')
    : t('Trending and Popular movies and TV show up here once an admin adds a TMDB key.');
}

// The tab to show: the one picked, if its app is set up, else the first
// that is (null when none is).
function shownKind(tabs, picked) {
  if (tabs.some(([k]) => k === picked)) return picked;
  return tabs.length ? tabs[0][0] : null;
}

// Trending and Popular movies, TV or books, minus what's on the server.
// Every card is the same size and its button sits at the bottom, so the
// buttons line up.
export default function Discover({ isAdmin }) {
  // Only kinds whose app is set up here: Movies needs Radarr, TV Sonarr,
  // Books Bindarr.
  const ready = useReadyKinds();
  const tabs = KINDS.filter(([k]) => ready.includes(k));
  const [picked, setKind] = useState('movie');
  const kind = shownKind(tabs, picked);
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
  // Rows that couldn't be loaded, by kind: their error shows, not a grey row.
  const [missed, setMissed] = useState({});

  const load = useCallback(async () => {
    if (!kind) return;
    await Promise.all(
      rowsOf(kind).map(async (which) => {
        try {
          const got = await api(`/discover?kind=${kind}&row=${which}`);
          if (kindNow.current !== kind) return; // switched meanwhile
          // An older server sends every row; keep the one asked for.
          const row = got.rows.find((r) => r.id === `${which}-${kind}`) || null;
          setData((d) => {
            const base = d && d.shown === kind ? d : { shown: kind, rows: {} };
            return { ...base, ready: got.ready, off: !!got.off, rows: { ...base.rows, [which]: row } };
          });
          setMissed((m) => ({ ...m, [kind]: (m[kind] || []).filter((w) => w !== which) }));
        } catch (err) {
          // The other row's answer doesn't hide this one's error.
          if (kindNow.current !== kind) return;
          // Popular anime is extra: without it (an older server, say) the page goes on.
          if (which !== 'anime') setError(err.message);
          setMissed((m) => ({ ...m, [kind]: [...new Set([...(m[kind] || []), which])] }));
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
  const rows = shown?.ready ? rowsOf(kind).map((which) => shown.rows[which]).filter(Boolean) : [];
  // Rows still on their way: grey shapes in their place (none once one
  // answer says the app isn't set up; a row that failed shows its error).
  const failed = missed[kind] || [];
  const waiting = shown && !shown.ready
    ? 0
    // Popular anime shows on only some servers: no grey row for it while it loads.
    : rowsOf(kind).filter((which) => which !== 'anime' && !(shown && which in shown.rows) && !failed.includes(which)).length;
  // Music with its answer in but no row: Popular albums are off, or
  // ListenBrainz hasn't sent a list yet.
  const noAlbums = kind === 'music' && shown?.ready && 'popular' in shown.rows && !shown.rows.popular;
  // Badges move while the page is open (approvals, downloads).
  const heard = useLive(liveIds(rows.flatMap((row) => row.items || [])));

  const action = (row, item) => {
    if (item.kind === 'music') {
      return <MusicAction item={item} busy={busy} className="poster-btn h-10 w-full"
        onRequest={(album) => ask({ kind: 'music', foreign_id: album.foreign_id })} />;
    }
    if (item.state === 'available') return <Status>{STATE_WORD.available}</Status>;
    if (item.kind === 'tv') {
      return (
        <button className="btn-card poster-btn h-10 w-full" disabled={busy} aria-label={t('Pick seasons of {title}', { title: item.title })}
          onClick={() => pick(row, item)}>
          {t('Request')}
        </button>
      );
    }
    // Someone else asked for it: Notify me adds you to their request.
    if (item.state !== 'none' && item.joinable) {
      return (
        <button className="btn-card poster-btn h-10 w-full" disabled={busy} aria-label={t('Notify me about {title}', { title: item.title })}
          onClick={() => (item.kind === 'book' ? pick(row, item) : ask({ kind: 'movie', tmdb_id: item.tmdb_id }))}>
          {t('Notify me')}
        </button>
      );
    }
    // With a badge on the poster, the box just says it's asked for.
    if (item.state !== 'none') return <Status>{item.badge ? t('Requested') : STATE_WORD[item.state] || t('Requested')}</Status>;
    if (item.kind === 'book') {
      return (
        <button className="btn-card poster-btn h-10 w-full" disabled={busy} aria-label={t('Pick formats of {title}', { title: item.title })}
          onClick={() => pick(row, item)}>
          {t('Request')}
        </button>
      );
    }
    return (
      <button className="btn-card poster-btn h-10 w-full" disabled={busy} aria-label={t('Request {title}', { title: item.title })}
        onClick={() => ask({ kind: 'movie', tmdb_id: item.tmdb_id })}>
        {t('Request')}
      </button>
    );
  };

  // Where the page is at least 56rem (896 px) wide, the source line sits
  // beside the tabs instead of under the rows, so when both rows fit the
  // screen the page doesn't scroll. The page's own width, not the
  // window's, so a folded sidebar counts.
  if (!kind) {
    const says = ready.length
      ? t('Discover shows trending movies, TV, books and albums once Radarr, Sonarr, Bindarr or Lidarr is connected. Search finds the rest.')
      : isAdmin ? NOTHING_SET_UP.admin : NOTHING_SET_UP.user;
    return (
      <div className="space-y-4">
        <h1 className="text-2xl font-semibold leading-tight">{t('Discover')}</h1>
        <p className="card max-w-2xl text-sm text-zinc-400">{says}</p>
      </div>
    );
  }
  return (
    <div className="@container space-y-4">
      <h1 className="text-2xl font-semibold leading-tight">{t('Discover')}</h1>
      <div className="grid grid-cols-[minmax(0,1fr)] gap-6 @4xl:grid-cols-[36rem_minmax(0,1fr)] @4xl:items-center">
        <div role="tablist" aria-label={t('What to discover')} className="flex w-full gap-1 rounded-lg border border-zinc-800 bg-zinc-900 p-1 sm:max-w-md lg:max-w-xl">
          {tabs.map(([k, label]) => (
            <button key={k} role="tab" aria-selected={kind === k} onClick={() => switchKind(k)}
              className={`min-h-[44px] flex-1 rounded-md text-sm font-medium lg:min-h-[48px] lg:text-base ${kind === k ? 'bg-zinc-800 text-amber-300' : 'text-zinc-400 hover:text-zinc-200'}`}>
              {t(label)}
            </button>
          ))}
        </div>
        {error && <p role="alert" className="text-sm text-red-400 @4xl:col-span-2">{error}</p>}
        {notice && <p role="status" className="text-sm text-emerald-400 @4xl:col-span-2">{notice}</p>}
        {shown && !shown.ready && <p className="text-sm text-zinc-400 @4xl:col-span-2">{notReady(kind, isAdmin)}</p>}
        {noAlbums && (
          <div className="card flex max-w-2xl flex-wrap items-center gap-3 text-sm text-zinc-400 @4xl:col-span-2">
            <p className="min-w-0 flex-[1_1_16rem]">
              {shown.off
                ? isAdmin
                  ? t('Popular albums are turned off. Turn them on under ListenBrainz on Settings > Connections.')
                  : t('Popular albums are turned off on this server.')
                : t("No popular albums right now: ListenBrainz hasn't sent a list. You can still search for any album or artist.")}
            </p>
            <Link to="/search" className="btn flex h-10 items-center px-4">{t('Search')}</Link>
          </div>
        )}
        {rows.map((row) => (
          <section key={row.id} aria-label={row.title} className="@4xl:col-span-2">
            <h3 className="mb-2 font-medium">{row.title}</h3>
            {row.error && <p className="text-sm text-zinc-500">{t("Couldn't load this row: {error}", { error: row.error })}</p>}
            {!row.error && row.items.length === 0 && (
              <p className="text-sm text-zinc-500">
                {kind === 'book'
                  ? t('Every book here is already on the server.')
                  : kind === 'music'
                    ? t('Every album here is already on the server.')
                    : t('Everything here is already on the server.')}
              </p>
            )}
            <PosterRow label={row.title}>
              {row.items.map((raw) => ({ ...raw, badge: liveCard(raw, heard) })).map((item) => (
                <li key={`${row.id}-${item.tmdb_id || item.foreign_id}`} className="flex min-w-0 flex-col gap-1">
                  {titlePath(item) ? (
                    <Link to={titlePath(item)} className="group block">
                      <Poster src={item.poster} title={item.title} kind={item.kind} badge={item.badge} />
                      <div className="mt-1 line-clamp-2 h-10 text-sm leading-5 group-hover:underline" title={item.title}>{item.title}</div>
                    </Link>
                  ) : (
                    <>
                      <Poster src={item.poster} title={item.title} kind={item.kind} badge={item.badge} />
                      <div className="line-clamp-2 h-10 text-sm leading-5" title={item.title}>{item.title}</div>
                    </>
                  )}
                  <div className="h-4 truncate text-xs leading-4 text-zinc-500">
                    {[
                      item.kind === 'book' ? item.author || item.year : item.kind === 'music' ? item.artist || item.year : item.year,
                      item.kind === 'music' && item.state === 'partial' ? albumState(item) : null,
                      item.kind !== 'music' && item.joinable && item.state !== 'none' && !item.badge && t('Requested'),
                    ]
                      .filter(Boolean)
                      .join(' · ')}
                  </div>
                  <BadgeProgress badge={item.badge} />
                  <div className="mt-auto">{action(row, item)}</div>
                </li>
              ))}
            </PosterRow>
            {picking && picking.row === row.id && (
              <div className="card mt-2">
                {!picking.item ? (
                  <LoadingLines label={t('Loading seasons…')} />
                ) : (
                  <>
                    <div className="flex items-baseline gap-2">
                      <h4 className="font-medium">{picking.item.title}</h4>
                      <button className="btn-quiet ml-auto" onClick={() => setPicking(null)}>{t('Close')}</button>
                    </div>
                    {picking.item.kind === 'tv' ? (
                      picking.item.seasons.every((s) => s.state !== 'none' && !s.joinable) ? (
                        <p className="mt-2 text-sm text-zinc-400">{t('Every season is on the server or already requested.')}</p>
                      ) : (
                        <SeasonPicker item={picking.item} busy={busy}
                          onRequest={(show, extra) => ask(tvBody(show, extra))} />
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
        {waiting > 0 && (
          <div role="status" className="space-y-6 @4xl:col-span-2">
            <span className="sr-only">{t('Loading…')}</span>
            {Array.from({ length: waiting }, (_, i) => <GreyPosterRow key={i} />)}
            <StillWorking />
          </div>
        )}
        {kind === 'book' || kind === 'music' ? (
          <p className="order-last text-xs text-zinc-500 @4xl:order-none @4xl:col-start-2 @4xl:row-start-1 @4xl:max-w-md @4xl:justify-self-end @4xl:text-right">
            {kind === 'book' ? t('Trending and Popular books come from Open Library.') : t('Popular albums come from ListenBrainz: the most played last week.')}
          </p>
        ) : (
          // TMDB's logo with an "i" for its notice; the notice itself is under About.
          <TmdbCredit what={t('Trending and Popular come from TMDB.')} side="left-0 @4xl:left-auto @4xl:right-0"
            className="order-last @4xl:order-none @4xl:col-start-2 @4xl:row-start-1 @4xl:justify-self-end" />
        )}
      </div>
    </div>
  );
}
