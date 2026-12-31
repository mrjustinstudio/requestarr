import { useCallback, useEffect, useRef, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router';
import { api } from '../api.js';
import { SeasonPicker } from './Search.jsx';
import { requestedNotice } from '../kinds.js';
import { PosterRow } from '../components/Posters.jsx';
import TrailerDialog from '../components/TrailerDialog.jsx';
import { ReportProblem } from '../components/ReportProblem.jsx';
import { BetterCopy } from '../components/BetterCopy.jsx';
import CastPhoto from '../components/CastPhoto.jsx';
import { FilmIcon, OnServerIcon, OpenIcon } from '../icons.jsx';
import { onServer } from '../problems.js';
import { betterNotice } from '../better.js';
import { castLine, jobWords } from '../people.js';
import Episodes from '../components/Episodes.jsx';
import { MovieSubtitles } from '../components/Subtitles.jsx';
import TmdbCredit from '../components/TmdbCredit.jsx';
import StatusBadge, { BadgeProgress } from '../components/StatusBadge.jsx';
import { liveCard, liveIds, livePlay, useLive } from '../badges.js';
import PlayLink from '../components/PlayLink.jsx';
import FreeUpList from '../components/NoLongerNeeded.jsx';
import { useFreeUp } from '../freeUp.js';
import MoreMenu from '../components/MoreMenu.jsx';
import { useFocusLater } from '../focusLater.js';
import { useToast } from '../toasts.js';
import { tvBody, useRights } from '../setUp.js';
import RequestOptions from '../components/RequestOptions.jsx';
import { NO_OPTIONS, optionsBody, optionsNotice, optionsOffered } from '../requestOptions.js';
import { regionName } from '../place.js';
import { N, labels, t, tp } from '../i18n.js';
import { PageFailed, TitleLoading } from '../components/PageStates.jsx';
import { imageSrc } from '../pictures.js';

const STATE_WORD = labels({
  available: N('On the server'),
  partial: N('Partly on the server'),
  requested: N('Requested'),
});

// Back where you came from, or Discover when the page was opened directly.
export function BackButton() {
  const navigate = useNavigate();
  return (
    <button type="button" className="btn-quiet" onClick={() => (window.history.state?.idx ? navigate(-1) : navigate('/'))}>
      {t('Back')}
    </button>
  );
}

// What sits where a button would: same place and size.
export function Status({ children, className = 'h-10 w-36' }) {
  return (
    <span className={`flex items-center justify-center rounded-md bg-zinc-800 px-2 text-center text-sm font-medium text-zinc-400 ${className}`}>
      {children}
    </span>
  );
}

// A title's big poster (or a person's photo), with its status badge at the
// top left when it has one. Album covers and artist photos are square.
export function BigPicture({ src, alt, kind, badge, square = false }) {
  const shape = square ? 'aspect-square' : 'aspect-[2/3]';
  return (
    <div className="relative">
      {src ? (
        <img src={imageSrc(src)} alt={alt} className={`${shape} w-full rounded-md object-cover`} />
      ) : (
        <div className={`${shape} w-full rounded-md bg-zinc-800`} aria-hidden="true" />
      )}
      <StatusBadge kind={kind} badge={badge} over />
    </div>
  );
}

function runtime(item) {
  if (!item.runtime) return null;
  if (item.kind === 'tv') return t('{n} min an episode', { n: item.runtime });
  const h = Math.floor(item.runtime / 60);
  const m = item.runtime % 60;
  return h ? t('{h}h {m}m', { h, m }) : t('{m}m', { m });
}

function years(item) {
  if (item.kind !== 'tv' || !item.year) return item.year;
  if (item.tmdb_status === 'Returning Series' || item.tmdb_status === 'In Production') return `${item.year}–`;
  return item.last_year && item.last_year !== item.year ? `${item.year}–${item.last_year}` : item.year;
}

function seasonsLine(item) {
  if (item.kind !== 'tv' || !item.season_count) return null;
  const s = tp(item.season_count, '{n} season', '{n} seasons');
  return item.episode_count ? `${s}, ${tp(item.episode_count, '{n} episode', '{n} episodes')}` : s;
}

// The cast: a row that scrolls sideways, each person opening their page.
// Every card is the same shape: the picture, two lines kept for the name,
// one for who they play.
function Cast({ cast, badges }) {
  if (!cast.length) return null;
  return (
    <section aria-label={t('Cast')}>
      <h2 className="mb-2 text-lg font-medium">{t('Cast')}</h2>
      <PosterRow label={t('Cast')} small>
        {cast.map((c) => {
          const line = castLine(c);
          const episodes = c.character && c.episodes ? ` (${tp(c.episodes, '{n} episode', '{n} episodes')})` : '';
          return (
            <li key={c.id} className="min-w-0">
              <Link to={`/person/${c.id}`} className="group block">
                <CastPhoto person={c} badges={badges} />
                <div className="mt-1.5 line-clamp-2 h-10 text-sm font-medium leading-5 group-hover:underline">{c.name}</div>
              </Link>
              <div className="truncate text-xs leading-5 text-zinc-500" title={line ? `${line}${episodes}` : undefined}>
                {line || '\u00a0'}
              </div>
            </li>
          );
        })}
      </PosterRow>
    </section>
  );
}

function Crew({ crew, kind }) {
  if (!crew.length) return null;
  return (
    <section aria-label={kind === 'tv' ? t('Created by') : t('Directors and writers')}>
      <h2 className="mb-2 text-lg font-medium">{kind === 'tv' ? t('Created by') : t('Directors and writers')}</h2>
      <ul className="flex flex-wrap gap-x-6 gap-y-2">
        {crew.map((c) => (
          <li key={c.id}>
            <Link to={`/person/${c.id}`} className="font-medium text-amber-300 underline">{c.name}</Link>
            {kind !== 'tv' && <span className="text-sm text-zinc-500"> · {jobWords(c.jobs)}</span>}
          </li>
        ))}
      </ul>
    </section>
  );
}

// "On the server" (or partly), with its check.
function OnTheServer({ words = STATE_WORD.available }) {
  return (
    <Status className="h-10 gap-2 px-3">
      <OnServerIcon />
      {words}
    </Status>
  );
}

// Request, Notify me, or where it stands. Shows pick their seasons.
function Action({ item, busy, onRequest }) {
  if (item.kind === 'tv') {
    if (!item.requestable) {
      if (item.state === 'available' || item.state === 'partial') return <OnTheServer words={STATE_WORD[item.state]} />;
      if (STATE_WORD[item.state]) return <Status>{STATE_WORD[item.state]}</Status>;
      return (
        <p className="text-sm text-zinc-400">
          {item.tvdb_id ? t("This show can't be requested yet.") : t("This show can't be requested: TVDB, which Sonarr uses, doesn't list it.")}
        </p>
      );
    }
    const picker = <SeasonPicker item={item} busy={busy} onRequest={onRequest} />;
    const canPick = item.seasons.some((s) => s.state === 'none' || s.joinable);
    if (canPick) return picker;
    if (item.state === 'available') return <OnTheServer />;
    return <Status>{STATE_WORD[item.state] || t('Requested')}</Status>;
  }
  if (item.state === 'available') return <OnTheServer />;
  if (item.joinable) {
    return (
      <button className="btn h-10 w-36" disabled={busy} aria-label={t('Notify me about {title}', { title: item.title })} onClick={() => onRequest(item)}>
        {t('Notify me')}
      </button>
    );
  }
  if (item.state !== 'none') return <Status>{item.mine ? t('You asked for it') : t('Requested')}</Status>;
  if (!item.requestable) return <p className="text-sm text-zinc-400">{t("Movies can't be requested yet.")}</p>;
  return (
    <button className="btn h-10 w-36" disabled={busy} aria-label={t('Request {title}', { title: item.title })} onClick={() => onRequest(item)}>
      {t('Request')}
    </button>
  );
}

// A Request (or Notify me) button shows: picks can go with it.
function canAsk(item) {
  if (!item.requestable) return false;
  if (item.kind === 'tv') return item.seasons.some((s) => s.state === 'none' || s.joinable);
  return item.state === 'none' || !!item.joinable;
}

// In 4K, for roles that can ask for 4K once a 4K Radarr or Sonarr is
// connected: where it stands, or Request in 4K (shows pick their seasons).
function FourK({ item, busy, onRequest }) {
  const [picking, setPicking] = useState(false);
  const four = item.four_k;
  if (!four) return null;
  const ask = (it, extra = {}) => onRequest(it, { ...extra, four_k: true });
  const where = {
    available: t('In 4K: on the server'),
    partial: t('In 4K: partly on the server'),
    requested: four.mine ? t('In 4K: you asked for it') : t('In 4K: requested'),
  }[four.state];
  if (item.kind === 'tv') {
    const seasons = (four.seasons || []).map((s) => ({ ...s, requested: s.state === 'requested' }));
    if (!seasons.some((s) => s.state === 'none')) return where ? <Status className="h-10 w-fit px-3">{where}</Status> : null;
    if (!picking) {
      return (
        <div className="space-y-1">
          {where && <p className="text-sm text-zinc-400">{where}</p>}
          <button type="button" className="btn-quiet h-10" disabled={busy} aria-label={t('Request {title} in 4K', { title: item.title })}
            onClick={() => setPicking(true)}>
            {t('Request in 4K…')}
          </button>
        </div>
      );
    }
    return (
      <div className="basis-full">
        <SeasonPicker item={{ ...item, seasons }} busy={busy} onRequest={ask} fourK />
      </div>
    );
  }
  if (where) return <Status className="h-10 w-fit px-3">{where}</Status>;
  return (
    <button type="button" className="btn-quiet h-10 w-36" disabled={busy} aria-label={t('Request {title} in 4K', { title: item.title })}
      onClick={() => ask(item)}>
      {t('Request in 4K')}
    </button>
  );
}

const QUIET = 'btn-quiet flex h-10 min-w-0 items-center gap-2 px-3';
const OPTIONS_BOX = 'title-request-options';
const BETTER_BOX = 'title-better-copy';
const REPORT_BOX = 'title-report';
const FREE_UP_BOX = 'title-free-up';
// Quiet buttons in the row at most (design rule C2.5); the rest go in "…".
const QUIET_MAX = 3;

// Whether the main action is a show's season list (a row of its own).
function picksSeasons(item) {
  return item.kind === 'tv' && item.requestable && item.seasons.some((s) => s.state === 'none' || s.joinable);
}

// Under the overview, one row (design rule C2.5): Request (or where it
// stands) as the main button, Play once it's on the server, up to three
// quiet ones (Request in 4K, Trailer, TMDB, IMDb), then the "…" menu for
// the rest: Request options, Get a better copy, Report a problem, No longer
// needed. What a menu item opens shows under the row. A show's season list
// sits above the row.
function TitleActions({ item, busy, onRequest, onAsked, onTrailer, options, play }) {
  const [open, setOpen] = useState(null);
  const toast = useToast();
  const focusLater = useFocusLater();
  const moreButton = useRef(null);
  const target = onServer(item);
  const rights = useRights();
  const freeUp = useFreeUp(item);
  // Radarr and Sonarr can't replace what only Plex, Jellyfin or Emby has.
  const canBetter = target && rights.better && ['movie', 'tv'].includes(target.kind) && !item.on_media_only;
  const canReport = target && rights.report;
  const offered = !!options && canAsk(item) && optionsOffered(rights, item.kind);
  // Once there's nothing to ask for (it got requested), the open options
  // box is gone for good: it comes back closed.
  const [wasOffered, setWasOffered] = useState(offered);
  if (offered !== wasOffered) {
    setWasOffered(offered);
    if (!offered && open === 'options') setOpen(null);
  }
  const show = (which, box) => {
    setOpen(which);
    focusLater(box);
  };
  const shut = () => {
    setOpen(null);
    focusLater(moreButton);
  };

  const tmdbLink = `https://www.themoviedb.org/${item.kind === 'tv' ? 'tv' : 'movie'}/${item.tmdb_id}`;
  const imdbLink = item.imdb_id && `https://www.imdb.com/title/${item.imdb_id}/`;
  // The quiet ones, most used first; past QUIET_MAX they're menu items.
  const quiet = [
    item.four_k && { key: 'fourk', node: <FourK key="fourk" item={item} busy={busy} onRequest={onRequest} /> },
    item.trailer && {
      key: 'trailer',
      node: (
        <button key="trailer" type="button" className={QUIET} aria-label={t('Trailer of {title}', { title: item.title })} onClick={onTrailer}>
          <FilmIcon />
          <span className="truncate">{t('Trailer')}</span>
        </button>
      ),
      menu: { label: t('Trailer'), onSelect: onTrailer },
    },
    {
      key: 'tmdb',
      node: (
        <a key="tmdb" className={QUIET} href={tmdbLink} target="_blank" rel="noreferrer" aria-label={t('{title} on TMDB', { title: item.title })}>
          TMDB
          <OpenIcon />
        </a>
      ),
      menu: { label: t('Open on {site}', { site: 'TMDB' }), onSelect: () => window.open(tmdbLink, '_blank', 'noopener,noreferrer') },
    },
    imdbLink && {
      key: 'imdb',
      node: (
        <a key="imdb" className={QUIET} href={imdbLink} target="_blank" rel="noreferrer" aria-label={t('{title} on IMDb', { title: item.title })}>
          IMDb
          <OpenIcon />
        </a>
      ),
      menu: { label: t('Open on {site}', { site: 'IMDb' }), onSelect: () => window.open(imdbLink, '_blank', 'noopener,noreferrer') },
    },
  ].filter(Boolean);
  const inRow = quiet.slice(0, QUIET_MAX);
  const spill = quiet.slice(QUIET_MAX).map((q) => q.menu).filter(Boolean);

  const more = [
    offered && open !== 'options' && { label: t('Request options…'), onSelect: () => show('options', OPTIONS_BOX) },
    offered && open === 'options' && {
      label: t('Hide request options'),
      onSelect: () => {
        setOpen(null);
        options.onChange(NO_OPTIONS);
      },
    },
    canBetter && open !== 'better' && { label: t('Get a better copy'), onSelect: () => show('better', BETTER_BOX) },
    canReport && open !== 'report' && { label: t('Report a problem'), onSelect: () => show('report', REPORT_BOX) },
    ...freeUp.menuItems(() => show('free', FREE_UP_BOX)),
    ...spill,
  ].filter(Boolean);

  const ownRow = picksSeasons(item);
  return (
    <div className="space-y-3">
      {ownRow && <Action item={item} busy={busy} onRequest={onRequest} />}
      <div className="flex flex-wrap items-center gap-2">
        {!ownRow && <Action item={item} busy={busy} onRequest={onRequest} />}
        {/* One accent button: when the season list's Request is above, Play is quiet. */}
        <PlayLink play={play} title={item.title} main={!ownRow} className="h-10 px-3" />
        {inRow.map((q) => q.node)}
        <MoreMenu ref={moreButton} label={t('More for {title}', { title: item.title })} items={more} />
      </div>
      {item.server_note && <p className="text-xs text-zinc-500">{item.server_note}</p>}
      {item.four_k?.note && <p className="text-xs text-zinc-500">{item.four_k.note}</p>}
      {offered && (
        <div className="max-w-lg">
          <RequestOptions boxId={OPTIONS_BOX} item={item} {...options} open={open === 'options'} onClose={shut} />
        </div>
      )}
      {open === 'better' && (
        <div id={BETTER_BOX} tabIndex={-1} role="group" aria-label={t('Get a better copy of {title}', { title: item.title })} className="max-w-lg outline-none"
          onKeyDown={(e) => {
            if (e.key === 'Escape') {
              e.preventDefault();
              shut();
            }
          }}>
          <BetterCopy kind={target.kind} title={item.title} tmdbId={item.tmdb_id} tvdbId={item.tvdb_id}
            onCancel={shut}
            onDone={(req) => {
              shut();
              toast.done(betterNotice(req));
              onAsked?.(req);
            }} />
        </div>
      )}
      {open === 'report' && (
        <div id={REPORT_BOX} tabIndex={-1} role="group" aria-label={t('Report a problem with {title}', { title: item.title })} className="max-w-lg outline-none"
          onKeyDown={(e) => {
            if (e.key === 'Escape') {
              e.preventDefault();
              shut();
            }
          }}>
          <ReportProblem kind={target.kind} title={item.title} target={target}
            onCancel={shut}
            onDone={() => {
              shut();
              toast.done(t('Thanks. An admin will look at it.'));
            }} />
        </div>
      )}
      {open === 'free' && <FreeUpList item={item} freeUp={freeUp} id={FREE_UP_BOX} onClose={shut} />}
    </div>
  );
}

function Details({ path }) {
  const [item, setItem] = useState(null);
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);
  const [trailer, setTrailer] = useState(false);
  // Request options (admins, request managers, roles that can pick).
  const [options, setOptions] = useState(NO_OPTIONS);
  const [people, setPeople] = useState(null);
  // The badge moves while the page is open (approval, download).
  const heard = useLive(liveIds(item ? [item] : []));
  const badge = item ? liveCard(item, heard) : null;
  const play = item ? livePlay(item, heard) : null;

  const load = useCallback(async () => {
    try {
      setItem(await api(path));
      setError(null);
    } catch (err) {
      setError(err.message);
    }
  }, [path]);

  useEffect(() => {
    load();
  }, [load]);

  const request = async (it, extra = {}) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    const body = {
      ...(it.kind === 'tv'
        ? tvBody(it, extra)
        : { kind: 'movie', tmdb_id: it.tmdb_id, ...(extra.four_k ? { four_k: true } : {}) }),
      ...optionsBody(options, !!extra.four_k),
    };
    try {
      const req = await api('/requests', { method: 'POST', body });
      setNotice(optionsNotice(req, people || [], options) || requestedNotice(req));
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  if (!item) {
    return (
      <div className="space-y-4">
        <BackButton />
        {error ? <PageFailed message={error} onRetry={load} /> : <TitleLoading tall label={t('Loading…')} />}
      </div>
    );
  }

  const meta = [years(item), item.certification, runtime(item), seasonsLine(item)].filter(Boolean);
  return (
    <article className="space-y-8">
      <BackButton />
      <div className="grid grid-cols-[7rem_minmax(0,1fr)] gap-x-4 gap-y-4 sm:grid-cols-[10rem_minmax(0,1fr)] md:grid-cols-[12rem_minmax(0,1fr)] md:gap-x-6 xl:grid-cols-[15rem_minmax(0,1fr)] xl:gap-x-8">
        <div className="md:row-span-2">
          <BigPicture src={item.poster} alt={t('Poster of {title}', { title: item.title })} kind={item.kind} badge={badge} />
        </div>
        <div className="min-w-0 space-y-1">
          <h1 className="text-2xl font-semibold leading-tight">{item.title}</h1>
          {item.original_title && <p className="text-sm text-zinc-500">{item.original_title}</p>}
          {meta.length > 0 && <p className="text-sm text-zinc-400">{meta.join(' · ')}</p>}
          <BadgeProgress badge={badge} className="max-w-xs pt-1" />
          {item.genres.length > 0 && <p className="text-sm text-zinc-400">{item.genres.join(', ')}</p>}
          {item.rating !== null && (
            <p className="text-sm text-zinc-400">
              {t('{rating} / 10 on TMDB ({votes} votes)', {
                rating: <span className="font-medium text-amber-300">{item.rating}</span>,
                votes: item.votes.toLocaleString(),
              })}
            </p>
          )}
        </div>
        <div className="col-span-2 space-y-4 md:col-span-1 md:col-start-2">
          {item.tagline && <p className="italic text-zinc-400">{item.tagline}</p>}
          {item.overview && <p className="max-w-3xl leading-relaxed text-zinc-200">{item.overview}</p>}
          {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
          {notice && <p role="status" className="text-sm text-emerald-400">{notice}</p>}
          <TitleActions key={`${item.kind}-${item.tmdb_id}`} item={item} busy={busy} onRequest={request} onAsked={load}
            onTrailer={() => setTrailer(true)} play={play}
            options={{ value: options, onChange: setOptions, people, onPeople: setPeople }} />
        </div>
      </div>
      {trailer && <TrailerDialog title={item.title} url={item.trailer} onClose={() => setTrailer(false)} />}
      {item.kind === 'movie' && item.state === 'available' && <MovieSubtitles tmdbId={item.tmdb_id} title={item.title} />}
      {item.kind === 'tv' && <Episodes item={item} onAsked={load} />}
      <WhereToWatch watch={item.where_to_watch} />
      <Cast cast={item.cast} badges={item.photo_badges !== false} />
      <Crew crew={item.crew} kind={item.kind} />
      <TmdbCredit what={t('Details come from TMDB.')} />
    </article>
  );
}

// Where to watch it in the person's country (My account, Language and
// country): TMDB's list, which comes from JustWatch and must say so.
const WAYS = [
  ['stream', N('Stream')],
  ['free', N('Free')],
  ['ads', N('Free with ads')],
  ['rent', N('Rent')],
  ['buy', N('Buy')],
];

function WhereToWatch({ watch }) {
  const ways = watch ? WAYS.filter(([way]) => watch[way]?.length) : [];
  if (ways.length === 0) return null;
  return (
    <section aria-labelledby="watch-head" className="space-y-3">
      <h2 id="watch-head" className="text-lg font-medium">{t('Where to watch in {region}', { region: regionName(watch.region) })}</h2>
      <dl className="space-y-2">
        {ways.map(([way, label]) => (
          <div key={way} className="flex flex-wrap items-center gap-x-3 gap-y-2">
            <dt className="w-28 text-sm text-zinc-400">{t(label)}</dt>
            <dd className="flex flex-wrap gap-2">
              {watch[way].map((s) => (
                <span key={s.id} className="flex items-center gap-1.5 rounded-sm border border-zinc-800 px-2 py-1 text-sm">
                  {s.logo && <img src={imageSrc(s.logo)} alt="" className="h-6 w-6 rounded-sm object-contain" loading="lazy" />}
                  {s.name}
                </span>
              ))}
            </dd>
          </div>
        ))}
      </dl>
      <p className="text-xs text-zinc-500">
        {t('Streaming information from JustWatch, through TMDB.')}{' '}
        {watch.link && (
          <a href={watch.link} target="_blank" rel="noopener noreferrer" className="underline">{t('All the ways to watch')}</a>
        )}
      </p>
    </section>
  );
}

// /title/movie/:id, /title/tv/:id (TMDB numbers) or /title/tvdb/:id (a
// show by its TVDB number, as requests keep it).
export default function TitlePage() {
  const { kind, id } = useParams();
  const path = `/title/${kind}/${id}`;
  // A new title starts fresh (no old page while the new one loads).
  return <Details key={path} path={path} />;
}
