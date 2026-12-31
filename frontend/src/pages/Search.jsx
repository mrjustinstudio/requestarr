import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router';
import Check from 'lucide-react/icons/check';
import { api } from '../api.js';
import { AskForBook } from '../components/AskForBook.jsx';
import { AskForChannel } from '../components/AskForChannel.jsx';
import { BookCard } from '../components/BookCard.jsx';
import { KindIcon } from '../components/KindIcon.jsx';
import { RecentSearches } from '../components/RecentSearches.jsx';
import { ReportProblem } from '../components/ReportProblem.jsx';
import { SeriesCards } from '../components/SeriesCards.jsx';
import StatusBadge, { BadgeProgress } from '../components/StatusBadge.jsx';
import { liveCard, liveIds, livePlay, useLive } from '../badges.js';
import PlayLink from '../components/PlayLink.jsx';
import { GreyCards, SearchButton, SearchSays } from '../components/Searching.jsx';
import { onServer } from '../problems.js';
import { emptyBefore, useRecent } from '../recent.js';
import { KINDS, KIND_NAMES, kindsFor, notSetUp, recentKind, tidy, useLiveSearch } from '../liveSearch.js';
import { bulkNotice } from '../books.js';
import { useSeries } from '../useSeries.js';
import { JOIN_HINT, canTick, requestedNotice, titlePath } from '../kinds.js';
import { albumState, typeWord } from '../music.js';
import MusicAction from '../components/MusicAction.jsx';
import { N, currentLanguage, labels, midSentence, t, tp } from '../i18n.js';
import { ComicAction } from './Comic.jsx';
import { NOTHING_SET_UP, searchKinds, tvBody, useReadyKinds, useRights, useWatchAlong } from '../setUp.js';
import { comicBody, runLine } from '../comics.js';
import { imageSrc } from '../pictures.js';

const STATE_LABEL = labels({ available: N('On the server'), requested: N('Requested'), downloading: N('Downloading'), none: '' });
const FIND = labels({
  movie: N('Find a movie'),
  tv: N('Find a TV show'),
  book: N('Find a book or author'),
  game: N('Find a game'),
  comic: N('Find a comic series'),
  music: N('Find an artist or album'),
  manga: N('Find a manga series'),
  magazine: N("Type a magazine's name"),
  podcast: N('Find a podcast'),
  person: N('Find an actor, director or writer'),
});

// The box's hint for the filters picked.
function placeholderFor(chips, allowed) {
  const kinds = kindsFor(chips, allowed);
  if (kinds.length === 1) return FIND[kinds[0]];
  const names = kinds.map((k) => (k === 'tv' ? (currentLanguage() === 'en' ? 'TV' : midSentence(t('TV'))) : midSentence(KIND_NAMES[k])));
  return t('Search {list} and {last}', { list: names.slice(0, -1).join(', '), last: names.at(-1) });
}

// How long settled words wait before they go into recent searches.
const KEEP_MS = 1500;

// The line under a result's title, as on Discover's cards.
function searchLine(item) {
  const parts =
    item.kind === 'book'
      ? [item.author ? t('by {author}', { author: item.author }) : null, item.year]
      : item.kind === 'game'
        ? [item.platform_name, item.year]
        : item.kind === 'comic'
          ? [runLine(item), item.followed ? t('Followed') : null]
          : item.kind === 'music'
            ? musicLine(item)
            : item.kind === 'manga'
              ? mangaLine(item)
              : item.kind === 'magazine'
                ? magazineLine(item)
                : item.kind === 'podcast'
                  ? podcastLine(item)
                  : [item.year];
  // With a badge, the badge says it.
  if (item.joinable && item.state !== 'none' && !item.badge) parts.push(t('Requested'));
  return parts.filter(Boolean).join(' · ');
}

// An artist: who they are; an album: whose, when, what, and how much of it is here.
function musicLine(item) {
  if (item.scope === 'artist') return [item.disambiguation, (item.genres || []).slice(0, 2).join(', ')];
  return [
    item.artist ? t('by {author}', { author: item.artist }) : null,
    item.year,
    typeWord(item.type),
    item.state === 'partial' ? albumState(item) : null,
  ];
}

// A manga series: who wrote it, when it began, how many volumes, and how
// many of them the server has when it's still getting them.
function mangaLine(item) {
  return [
    item.author ? t('by {author}', { author: item.author }) : null,
    item.year,
    item.volumes ? tp(item.volumes, '{n} volume', '{n} volumes') : null,
    item.have > 0 && item.state !== 'available' ? t('{n} on the server', { n: item.have }) : null,
  ];
}

// A magazine the server has: who publishes it and how many issues are in.
// The last card asks for the name as typed.
function magazineLine(item) {
  if (item.ask) return [t("Ask for it by this name: new issues come once it's approved")];
  return [item.publisher, item.have > 0 ? tp(item.have, '{n} issue on the server', '{n} issues on the server') : null];
}

// A podcast: who makes it, what it's about, how many episodes it has, and
// Apple's Explicit mark. One the server follows says how many are in.
function podcastLine(item) {
  return [
    item.author ? t('by {author}', { author: item.author }) : null,
    (item.genres || [])[0],
    item.episodes ? tp(item.episodes, '{n} episode', '{n} episodes') : null,
    item.explicit ? t('Explicit') : null,
    item.in_audiobookshelf && item.state !== 'available' ? t('New episodes come on their own') : null,
  ];
}

// The button, or what's already true, at the bottom of a card. Shows and
// books are asked for in their picker, so only their state shows here when
// nothing can be picked.
function MainAction({ item, busy, onRequest }) {
  // Padded like the buttons beside it, so on a narrow card the two share the
  // row evenly and a long word wraps centred.
  const pill = (word) => (
    <span className="row-btn flex items-center justify-center rounded-md bg-zinc-800 px-3 text-center text-sm font-medium text-zinc-400">
      {word}
    </span>
  );
  if (item.kind === 'comic') return <ComicAction item={item} busy={busy} onRequest={onRequest} className="row-btn" />;
  if (item.kind === 'music') return <MusicAction item={item} busy={busy} onRequest={onRequest} />;
  if (item.kind === 'tv' || item.kind === 'book') {
    const parts = item.kind === 'tv' ? item.seasons : item.formats;
    if (parts.some(canTick) || !STATE_LABEL[item.state]) return null;
    return pill(slotWord(item));
  }
  if (item.state === 'none') {
    if (item.provider === null) return null;
    return <button className="btn-card row-btn" disabled={busy} onClick={() => onRequest(item)}>{t('Request')}</button>;
  }
  if (item.joinable) {
    return (
      <button className="btn-card row-btn" disabled={busy} aria-label={t('Notify me about {title}', { title: item.title })}
        onClick={() => onRequest(item)}>
        {t('Notify me')}
      </button>
    );
  }
  return pill(slotWord(item));
}

// The grey box where a button would be. With a badge saying where it is,
// the box just says it's on the server or asked for.
function slotWord(item) {
  if (item.badge) return item.state === 'available' ? STATE_LABEL.available : t('Requested');
  return STATE_LABEL[item.state] || t('Requested');
}

// Album covers and artist photos are square.
function Poster({ src, title, square = false }) {
  const shape = square ? 'aspect-square' : 'aspect-[2/3]';
  if (!src) return <div className={`${shape} w-20 shrink-0 rounded-sm bg-zinc-800`} aria-hidden="true" />;
  return <img src={imageSrc(src)} alt="" title={title} loading="lazy" className={`${shape} w-20 shrink-0 rounded-sm object-cover`} />;
}

// Seasons on the server or already yours show ticked and can't change;
// one someone else asked for can be ticked to join their request.
// A show with 4 or more seasons can come a season at a time.
export const ALONG_MIN = 4;
const ALONG_WORDS =
  N('Starts with the first seasons. Each time you finish one on Plex, the next downloads, so you stay ahead. It pauses after a few weeks without watching.');

export function SeasonPicker({ item, onRequest, busy, kindIcon = false, fourK = false }) {
  const open = item.seasons.filter((s) => s.state === 'none').map((s) => s.number);
  const [picked, setPicked] = useState(open);
  const [mode, setMode] = useState('all');
  // Watch as you go isn't for 4K.
  const offered = useWatchAlong() && !fourK && item.seasons.filter((s) => s.number >= 1).length >= ALONG_MIN && open.length > 0;
  const toggle = (n) => setPicked((p) => (p.includes(n) ? p.filter((x) => x !== n) : [...p, n].sort((a, b) => a - b)));
  if (!item.seasons.some(canTick)) return null;
  const fresh = picked.filter((n) => open.includes(n));
  const along = offered && mode === 'along';
  return (
    <div className="mt-2 space-y-2">
      {offered && (
        <div role="radiogroup" aria-label={t('How to get {title}', { title: item.title })} className="flex flex-wrap gap-2 text-sm">
          {[['all', t('All seasons')], ['along', t('Watch as you go')]].map(([key, words]) => (
            <label key={key} className={`flex min-h-10 cursor-pointer items-center gap-2 rounded-md border px-3 ${mode === key ? 'border-amber-400' : 'border-zinc-700'}`}>
              <input type="radio" name={`along-${item.tvdb_id}`} className="accent-amber-400" checked={mode === key}
                disabled={busy} onChange={() => setMode(key)} />
              {words}
            </label>
          ))}
        </div>
      )}
      {along ? (
        <>
          <p className="max-w-md text-xs text-zinc-400">{t(ALONG_WORDS)}</p>
          <div className="flex flex-wrap items-center gap-2">
            {kindIcon && <KindIcon kinds={['tv']} />}
            <button className={`btn ${kindIcon ? 'row-btn' : ''}`} disabled={busy} onClick={() => onRequest(item, { along: true })}>
              {t('Request with Watch as you go')}
            </button>
          </div>
        </>
      ) : (
      <>
      <div className="flex flex-wrap gap-2 text-xs">
        {item.seasons.map((s) => (
          <label key={s.number} className={`flex items-center gap-1 rounded-sm border px-2 py-1 ${canTick(s) ? 'border-zinc-700' : 'border-zinc-800 text-zinc-500'}`}>
            <input type="checkbox" disabled={!canTick(s) || busy} checked={canTick(s) ? picked.includes(s.number) : true}
              onChange={() => toggle(s.number)} aria-label={t('Season {n}', { n: s.number })} />
            {t('Season {n}', { n: s.number })}
            {s.state !== 'none' && ` · ${STATE_LABEL[s.state]}`}
          </label>
        ))}
      </div>
      {item.seasons.some((s) => s.joinable) && <p className="text-xs text-zinc-500">{t(JOIN_HINT)}</p>}
      {/* On a result card (beside the TV icon) it's one of the card's row buttons. */}
      <div className="flex flex-wrap items-center gap-2">
        {kindIcon && <KindIcon kinds={['tv']} />}
        <button className={`btn ${kindIcon ? 'row-btn' : ''}`} disabled={busy || picked.length === 0} onClick={() => onRequest(item, { seasons: picked })}>
          {fresh.length === 0 && picked.length > 0
            ? t('Notify me')
            : fourK
              ? tp(fresh.length, 'Request season in 4K', 'Request {n} seasons in 4K')
              : tp(fresh.length, 'Request season', 'Request {n} seasons')}
        </button>
      </div>
      </>
      )}
    </div>
  );
}

function bodyFor(item, extra) {
  if (item.kind === 'movie') return { kind: 'movie', tmdb_id: item.tmdb_id };
  if (item.kind === 'tv') return tvBody(item, extra);
  if (item.kind === 'book') {
    return { kind: 'book', provider: item.provider, foreign_id: item.foreign_id, formats: extra.formats };
  }
  if (item.kind === 'comic') return comicBody(item);
  if (item.kind === 'music') return { kind: 'music', foreign_id: item.foreign_id };
  if (item.kind === 'manga') return { kind: 'manga', provider: 'anilist', foreign_id: item.foreign_id };
  // The server makes the id from the name.
  if (item.kind === 'magazine') return { kind: 'magazine', name: item.title };
  // The title only helps the server find it again; what's kept comes from Audiobookshelf.
  if (item.kind === 'podcast') return { kind: 'podcast', provider: 'itunes', foreign_id: item.foreign_id, name: item.title };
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
  if (item.kind === 'music') return `music-${item.scope}-${item.foreign_id}`;
  if (item.kind === 'manga') return `manga-${item.foreign_id}`;
  if (item.kind === 'magazine') return `magazine-${item.ask ? 'ask-' : ''}${item.foreign_id}`;
  if (item.kind === 'podcast') return `podcast-${item.foreign_id}`;
  return `book-${item.provider}-${item.foreign_id}`;
}

// A person found: photo, name and what they're known for, opening their page.
function PersonResult({ p }) {
  return (
    <li className="card flex min-w-0 items-start gap-4">
      <Link to={`/person/${p.id}`} aria-label={t('Open {name}', { name: p.name })} className="shrink-0">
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

// One kind's results, as cards.
function ResultList({ items: found, heard, busy, reporting, setReporting, setNotice, onRequest }) {
  const { report } = useRights();
  // Something on the server can be reported, if the profile's role allows it.
  const canReport = (item) => report && onServer(item);
  // Each card's badge with what /api/live has said since.
  const items = found.map((item) => (
    item.request_ids ? { ...item, badge: liveCard(item, heard), play: livePlay(item, heard) } : item
  ));
  return (
    <ul className="grid grid-cols-1 gap-3 @2xl:grid-cols-2 @7xl:grid-cols-3">
      {items.map((item) => item.kind === 'person' ? <PersonResult key={keyOf(item)} p={item} /> : item.kind === 'book' ? (
        <BookCard key={keyOf(item)} item={item} busy={busy} onRequest={onRequest}
          actions={canReport(item) && reporting !== keyOf(item) ? (
            <button className="btn-quiet row-btn" aria-label={t('Report a problem with {title}', { title: item.title })}
              onClick={() => { setReporting(keyOf(item)); setNotice(null); }}>
              {t('Report')}
            </button>
          ) : null}
          below={canReport(item) && reporting === keyOf(item) ? (
            <ReportProblem kind={item.kind} title={item.title} target={onServer(item)}
              onCancel={() => setReporting(null)}
              onDone={() => { setReporting(null); setNotice(t('Thanks. An admin will look at it.')); }} />
          ) : null} />
      ) : (
        <li key={keyOf(item)} className="card flex min-w-0 items-start gap-4">
          {titlePath(item) ? (
            <Link to={titlePath(item)} aria-label={t('Open {title}', { title: item.title })} className="shrink-0">
              <Poster src={item.poster} title={item.title} square={item.kind === 'music'} />
            </Link>
          ) : (
            <Poster src={item.poster} title={item.title} square={item.kind === 'music'} />
          )}
          <div className="min-w-0 flex-1">
            <h3 className="line-clamp-2 font-medium">
              {titlePath(item) ? <Link to={titlePath(item)} className="hover:underline">{item.title}</Link> : item.title}
            </h3>
            {item.badge && <div className="mt-1"><StatusBadge kind={item.kind} badge={item.badge} /></div>}
            <p className="h-5 truncate text-sm leading-5 text-zinc-500">{searchLine(item)}</p>
            <BadgeProgress badge={item.badge} className="mt-1 max-w-xs" />
            <PlayLink play={item.play} title={item.title} className="mt-2" />
            {(item.overview || item.deck) && <p className="mt-1 line-clamp-3 text-sm text-zinc-400">{item.overview || item.deck}</p>}
            {/* A show's seasons have their own Request; the TV icon goes beside it. */}
            {item.kind === 'tv' && <SeasonPicker item={item} busy={busy} onRequest={onRequest} kindIcon />}
            {/* The Request bar: what it is, then Request (or where it stands) and Report sharing the rest, as on
                book cards. On a narrow card Report goes under, so no button is squeezed past its words. */}
            <div className="mt-3 flex flex-wrap items-center gap-2 empty:hidden">
              {!(item.kind === 'tv' && item.seasons.some(canTick)) && <KindIcon kinds={[item.kind]} />}
              <MainAction item={item} busy={busy} onRequest={onRequest} />
              {canReport(item) && reporting !== keyOf(item) && (
                <button className="btn-quiet row-btn" aria-label={t('Report a problem with {title}', { title: item.title })}
                  onClick={() => { setReporting(keyOf(item)); setNotice(null); }}>
                  {t('Report')}
                </button>
              )}
            </div>
            {canReport(item) && reporting === keyOf(item) && (
              <ReportProblem kind={item.kind} title={item.title} target={onServer(item)}
                onCancel={() => setReporting(null)}
                onDone={() => { setReporting(null); setNotice(t('Thanks. An admin will look at it.')); }} />
            )}
          </div>
        </li>
      ))}
    </ul>
  );
}

export default function Search({ isAdmin = false }) {
  // Only kinds whose app is set up here can be searched for. YouTube
  // channels aren't searched: they're asked for by address or name.
  const ready = useReadyKinds();
  const allowed = searchKinds(ready, KINDS);
  const channels = ready.includes('youtube');
  const series = useSeries();
  // Book series go with a books-only search: they can take longer.
  const lookSeries = (words, ch) => {
    if (ch.length === 1 && ch[0] === 'book' && tidy(words).length >= 2) series.look(tidy(words));
    else series.clear();
  };
  const live = useLiveSearch({ onSettle: lookSeries, kinds: allowed });
  const { q, chips, platform, settled, rows } = live;
  const [platforms, setPlatforms] = useState(null);
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);
  const [reporting, setReporting] = useState(null);
  const kept = useRef(new Set()); // searches already in recent searches
  const showRecent = tidy(q) === '' && !settled;
  const recent = useRecent(showRecent);
  const many = kindsFor(chips, allowed).length > 1;
  const booksOnly = chips.length === 1 && chips[0] === 'book';
  const gamesPicked = chips.includes('game');
  const keepKind = recentKind(chips);

  useEffect(() => {
    if (!gamesPicked || platforms !== null) return;
    api('/search/platforms')
      .then(setPlatforms)
      .catch(() => setPlatforms([]));
  }, [gamesPicked, platforms]);

  // Settled words go into recent searches once their answers are in and
  // nothing changes for a moment (an explicit search of one kind is kept by
  // the server itself).
  useEffect(() => {
    if (!live.done) return undefined;
    const what = JSON.stringify([keepKind, settled.toLowerCase(), platform]);
    if (kept.current.has(what)) return undefined;
    const timer = setTimeout(() => {
      kept.current.add(what);
      api('/searches', { method: 'POST', body: { kind: keepKind, q: settled, platform: gamesPicked ? platform || null : null, found: live.found } }).catch(() => {});
    }, KEEP_MS);
    return () => clearTimeout(timer);
  }, [live.done, live.found, keepKind, settled, platform, gamesPicked]);

  const type = (words) => {
    live.type(words);
    setError(null);
    setNotice(null);
    setReporting(null);
    if (tidy(words).length < 2) series.clear();
  };

  // Enter or Search: right away. One kind is kept by the server; every kind
  // is kept as one "All" search.
  const run = (e) => {
    e.preventDefault();
    if (tidy(q).length < 2) return;
    const one = keepKind !== 'all';
    if (one) kept.current.add(JSON.stringify([keepKind, tidy(q).toLowerCase(), platform]));
    live.searchNow(q, { keep: one });
  };

  const again = (r) => {
    const ch = r.kind === 'all' ? [] : [r.kind];
    if (r.kind !== 'all') kept.current.add(JSON.stringify([r.kind, tidy(r.words).toLowerCase(), r.platform || '']));
    live.searchNow(r.words, { ch, plat: r.platform || '', keep: r.kind !== 'all' });
  };

  const toggle = (k) => {
    const next = chips.includes(k) ? chips.filter((c) => c !== k) : [...chips, k];
    live.setChips(next);
    setReporting(null);
    if (settled) lookSeries(settled, next);
  };

  const showAll = () => {
    live.setChips([]);
    series.clear();
  };

  // After asking, that kind comes back with where each one stands now.
  const ask = async (path, body, words, kind) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      setNotice(words(await api(path, { method: 'POST', body })));
      if (kind === 'book') series.again();
      live.refresh(kind);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const request = (item, extra = {}) => ask('/requests', bodyFor(item, extra), requestedNotice, item.kind);
  const requestSeries = (list, formats, s) => ask(
    '/requests/books',
    { items: list.map((b) => ({ provider: b.provider, foreign_id: b.foreign_id })), formats, series: s.id },
    bulkNotice,
    'book',
  );

  const searching = live.waiting || live.loading;
  // Nothing found only once every row (and a books search's series) has answered.
  // Kinds that aren't set up don't show among many, unless none is.
  const shown = many && !(live.done && rows.every(notSetUp)) ? rows.filter((r) => !notSetUp(r)) : rows;
  const found = live.done && !(booksOnly && series.looking) ? live.found + (booksOnly ? series.found.length : 0) : undefined;
  const allFailed = live.done && shown.length > 0 && shown.every((r) => r.status === 'error');
  // Said while it runs again, too.
  const before = settled && !(found > 0) ? emptyBefore(recent.rows, { kind: keepKind, words: settled, platform }) : null;
  // Before the first answer, grey cards show at once, while typing pauses.
  const display = live.waiting && !settled ? kindsFor(chips, allowed).map((kind) => ({ kind, status: 'loading' })) : shown;
  // Badges move while the results are open (approvals, downloads).
  const heard = useLive(liveIds(display.flatMap((r) => r.results || [])));
  const listProps = { heard, busy, reporting, setReporting, setNotice, onRequest: request };

  const asked = (said) => {
    setNotice(said);
    setError(null);
    window.scrollTo?.({ top: 0 });
  };

  if (allowed.length === 0) {
    return (
      <div className="space-y-4">
        <h1 className="text-2xl font-semibold leading-tight">{t('Search')}</h1>
        {notice && <p role="status" className="text-sm text-emerald-400">{notice}</p>}
        {channels ? <AskForChannel onDone={asked} /> : (
          <p className="card max-w-2xl text-sm text-zinc-400">{isAdmin ? NOTHING_SET_UP.admin : NOTHING_SET_UP.user}</p>
        )}
      </div>
    );
  }
  return (
    <div className="space-y-4">
      <h1 className="text-2xl font-semibold leading-tight">{t('Search')}</h1>
      <form onSubmit={run} className="card flex max-w-5xl flex-wrap items-center gap-2">
        <div className="flex w-full flex-wrap gap-1.5 text-sm sm:w-auto" role="group" aria-label={t('What to search')}>
          <button type="button" aria-pressed={chips.length === 0} onClick={showAll}
            className={`rounded-full border px-3 py-1 ${chips.length === 0 ? 'border-amber-400 bg-zinc-700 text-amber-400' : 'border-zinc-700 text-zinc-300'}`}>
            {t('All')}
          </button>
          {allowed.map((k) => (
            <button key={k} type="button" aria-pressed={chips.includes(k)} onClick={() => toggle(k)}
              className={`rounded-full border px-3 py-1 ${chips.includes(k) ? 'border-amber-400 bg-zinc-700 text-amber-400' : 'border-zinc-700 text-zinc-300'}`}>
              {chips.includes(k) && <Check size={14} strokeWidth={2.5} aria-hidden="true" className="-ml-0.5 mr-1 inline align-[-2px]" />}
              {KIND_NAMES[k]}
            </button>
          ))}
        </div>
        {gamesPicked && platforms && platforms.length > 0 && (
          <select className="field w-auto max-w-full" aria-label={t('Platform')} value={platform} onChange={(e) => live.setPlatform(e.target.value)}>
            <option value="">{t('All platforms')}</option>
            {platforms.map((p) => <option key={p.slug} value={p.slug}>{p.name}</option>)}
          </select>
        )}
        <input className="field min-w-0 flex-1" placeholder={placeholderFor(chips, allowed)} data-search-box
          aria-label={t('Search')} value={q} onChange={(e) => type(e.target.value)} />
        <SearchButton searching={searching} disabled={tidy(q).length < 2} />
      </form>
      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      {notice && <p role="status" className="text-sm text-emerald-400">{notice}</p>}
      {before && <p role="status" className="text-sm text-zinc-300">{before}</p>}
      {showRecent && (
        <RecentSearches rows={recent.rows.filter((r) => r.kind === 'all' || allowed.includes(r.kind))}
          onPick={again} onRemove={recent.remove} onClear={recent.clear} />
      )}
      <div className="@container space-y-6">
        <SearchSays searching={searching ? tidy(q) : null} found={allFailed ? undefined : found} words={settled || q} />
        {booksOnly && settled && (
          <SeriesCards looking={series.looking} found={series.found} limit={series.limit} busy={busy} onRequest={requestSeries} />
        )}
        {display.map((r) => {
          if (many && r.status === 'done' && r.results.length === 0) return null;
          return (
            <section key={r.kind} aria-label={KIND_NAMES[r.kind]} aria-busy={r.status === 'loading' || undefined}>
              {many && (
                <h2 className="mb-2 flex items-center gap-2 font-medium">
                  <KindIcon kinds={[r.kind]} />
                  {KIND_NAMES[r.kind]}
                  {r.status === 'done' && <span className="text-sm font-normal text-zinc-400">{r.results.length}</span>}
                </h2>
              )}
              {r.status === 'loading' && !r.results && <GreyCards kind={r.kind} count={many ? 2 : 6} />}
              {r.status === 'error' && (
                <p role={many ? undefined : 'alert'} className={`text-sm ${many ? 'text-zinc-400' : 'text-red-400'}`}>
                  {many ? t("Couldn't search {kind} right now: {error}", { kind: midSentence(KIND_NAMES[r.kind]), error: r.error }) : r.error}
                </p>
              )}
              {r.results && r.status !== 'error' && <ResultList items={r.results} {...listProps} />}
            </section>
          );
        })}
        {booksOnly && live.done && (
          <div className="mt-4"><AskForBook words={settled} onDone={asked} /></div>
        )}
        {channels && !settled && <div className="mt-4"><AskForChannel onDone={asked} /></div>}
      </div>
    </div>
  );
}
