import { useCallback, useEffect, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router';
import { api } from '../api.js';
import { SeasonPicker } from './Search.jsx';
import { requestedNotice } from '../kinds.js';
import { PosterRow } from '../components/Posters.jsx';
import TrailerDialog from '../components/TrailerDialog.jsx';
import { ReportButton } from '../components/ReportProblem.jsx';

const STATE_WORD = {
  available: 'On the server',
  partial: 'Partly on the server',
  requested: 'Requested',
};

// Back where you came from, or Discover when the page was opened directly.
export function BackButton() {
  const navigate = useNavigate();
  return (
    <button type="button" className="btn-quiet" onClick={() => (window.history.state?.idx ? navigate(-1) : navigate('/'))}>
      Back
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

export function BigPicture({ src, alt }) {
  if (!src) return <div className="aspect-[2/3] w-full rounded-md bg-zinc-800" aria-hidden="true" />;
  return <img src={src} alt={alt} className="aspect-[2/3] w-full rounded-md object-cover" />;
}

function runtime(item) {
  if (!item.runtime) return null;
  if (item.kind === 'tv') return `${item.runtime} min an episode`;
  const h = Math.floor(item.runtime / 60);
  const m = item.runtime % 60;
  return h ? `${h}h ${m}m` : `${m}m`;
}

function years(item) {
  if (item.kind !== 'tv' || !item.year) return item.year;
  if (item.tmdb_status === 'Returning Series' || item.tmdb_status === 'In Production') return `${item.year}–`;
  return item.last_year && item.last_year !== item.year ? `${item.year}–${item.last_year}` : item.year;
}

function seasonsLine(item) {
  if (item.kind !== 'tv' || !item.season_count) return null;
  const s = item.season_count === 1 ? '1 season' : `${item.season_count} seasons`;
  return item.episode_count ? `${s}, ${item.episode_count} episodes` : s;
}

// The cast: a row that scrolls sideways, each person opening their page.
function Cast({ cast }) {
  if (!cast.length) return null;
  return (
    <section aria-label="Cast">
      <h2 className="mb-2 text-lg font-medium">Cast</h2>
      <PosterRow label="Cast" small>
        {cast.map((c) => (
          <li key={c.id} className="min-w-0">
            <Link to={`/person/${c.id}`} className="group block">
              {c.photo ? (
                <img src={c.photo} alt="" loading="lazy" className="aspect-[2/3] w-full rounded-sm object-cover" />
              ) : (
                <div className="flex aspect-[2/3] w-full items-center justify-center rounded-sm bg-zinc-800 text-2xl text-zinc-600" aria-hidden="true">
                  {c.name.slice(0, 1)}
                </div>
              )}
              <div className="mt-1 line-clamp-2 text-sm leading-5 group-hover:underline">{c.name}</div>
            </Link>
            {c.character && <div className="line-clamp-2 text-xs text-zinc-500">{c.character}</div>}
            {c.episodes ? <div className="text-xs text-zinc-500">{c.episodes === 1 ? '1 episode' : `${c.episodes} episodes`}</div> : null}
          </li>
        ))}
      </PosterRow>
    </section>
  );
}

function Crew({ crew, kind }) {
  if (!crew.length) return null;
  return (
    <section aria-label={kind === 'tv' ? 'Created by' : 'Directors and writers'}>
      <h2 className="mb-2 text-lg font-medium">{kind === 'tv' ? 'Created by' : 'Directors and writers'}</h2>
      <ul className="flex flex-wrap gap-x-6 gap-y-2">
        {crew.map((c) => (
          <li key={c.id}>
            <Link to={`/person/${c.id}`} className="font-medium text-amber-300 hover:underline">{c.name}</Link>
            {kind !== 'tv' && <span className="text-sm text-zinc-500"> · {c.jobs.join(', ')}</span>}
          </li>
        ))}
      </ul>
    </section>
  );
}

// Request, Notify me, or where it stands. Shows pick their seasons.
function Action({ item, busy, onRequest }) {
  if (item.kind === 'tv') {
    if (!item.requestable) {
      if (STATE_WORD[item.state]) return <Status>{STATE_WORD[item.state]}</Status>;
      return (
        <p className="text-sm text-zinc-400">
          {item.tvdb_id ? "This show can't be requested yet." : "This show can't be requested: TVDB, which Sonarr uses, doesn't list it."}
        </p>
      );
    }
    const picker = <SeasonPicker item={item} busy={busy} onRequest={onRequest} />;
    const canPick = item.seasons.some((s) => s.state === 'none' || s.joinable);
    return canPick ? picker : <Status>{STATE_WORD[item.state] || 'Requested'}</Status>;
  }
  if (item.state === 'available') return <Status>{STATE_WORD.available}</Status>;
  if (item.joinable) {
    return (
      <button className="btn h-10 w-36" disabled={busy} aria-label={`Notify me about ${item.title}`} onClick={() => onRequest(item)}>
        Notify me
      </button>
    );
  }
  if (item.state !== 'none') return <Status>{item.mine ? 'You asked for it' : 'Requested'}</Status>;
  if (!item.requestable) return <p className="text-sm text-zinc-400">Movies can't be requested yet.</p>;
  return (
    <button className="btn h-10 w-36" disabled={busy} aria-label={`Request ${item.title}`} onClick={() => onRequest(item)}>
      Request
    </button>
  );
}

function Details({ path }) {
  const [item, setItem] = useState(null);
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);
  const [trailer, setTrailer] = useState(false);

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
    const body = it.kind === 'tv' ? { kind: 'tv', tvdb_id: it.tvdb_id, seasons: extra.seasons } : { kind: 'movie', tmdb_id: it.tmdb_id };
    try {
      setNotice(requestedNotice(await api('/requests', { method: 'POST', body })));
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
        {error ? <p role="alert" className="text-sm text-red-400">{error}</p> : <p className="text-sm text-zinc-400">Loading…</p>}
      </div>
    );
  }

  const meta = [years(item), item.certification, runtime(item), seasonsLine(item)].filter(Boolean);
  const tmdbLink = `https://www.themoviedb.org/${item.kind === 'tv' ? 'tv' : 'movie'}/${item.tmdb_id}`;
  return (
    <article className="space-y-8">
      <BackButton />
      <div className="grid grid-cols-[7rem_minmax(0,1fr)] gap-x-4 gap-y-4 sm:grid-cols-[10rem_minmax(0,1fr)] md:grid-cols-[12rem_minmax(0,1fr)] md:gap-x-6 xl:grid-cols-[15rem_minmax(0,1fr)] xl:gap-x-8">
        <div className="md:row-span-2">
          <BigPicture src={item.poster} alt={`Poster of ${item.title}`} />
        </div>
        <div className="min-w-0 space-y-1">
          <h1 className="text-2xl font-semibold leading-tight">{item.title}</h1>
          {item.original_title && <p className="text-sm text-zinc-500">{item.original_title}</p>}
          {meta.length > 0 && <p className="text-sm text-zinc-400">{meta.join(' · ')}</p>}
          {item.genres.length > 0 && <p className="text-sm text-zinc-400">{item.genres.join(', ')}</p>}
          {item.rating !== null && (
            <p className="text-sm text-zinc-400">
              <span className="font-medium text-amber-300">{item.rating}</span> / 10 on TMDB ({item.votes.toLocaleString()} votes)
            </p>
          )}
        </div>
        <div className="col-span-2 space-y-4 md:col-span-1 md:col-start-2">
          {item.tagline && <p className="italic text-zinc-400">{item.tagline}</p>}
          {item.overview && <p className="max-w-3xl leading-relaxed text-zinc-200">{item.overview}</p>}
          {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
          {notice && <p role="status" className="text-sm text-emerald-400">{notice}</p>}
          <Action item={item} busy={busy} onRequest={request} />
          {item.server_note && <p className="text-xs text-zinc-500">{item.server_note}</p>}
          <div className="flex flex-wrap gap-2">
            {item.trailer && (
              <button type="button" className="btn-quiet h-10" onClick={() => setTrailer(true)}>
                Watch the trailer
              </button>
            )}
            <a className="btn-quiet inline-flex h-10 items-center" href={tmdbLink} target="_blank" rel="noreferrer">TMDB</a>
            {item.imdb_id && (
              <a className="btn-quiet inline-flex h-10 items-center" href={`https://www.imdb.com/title/${item.imdb_id}/`} target="_blank" rel="noreferrer">
                IMDb
              </a>
            )}
            <ReportButton item={item} />
          </div>
        </div>
      </div>
      {trailer && <TrailerDialog title={item.title} url={item.trailer} onClose={() => setTrailer(false)} />}
      <Cast cast={item.cast} />
      <Crew crew={item.crew} kind={item.kind} />
      <p className="text-xs text-zinc-500">
        Details come from TMDB. This product uses the TMDB API but is not endorsed or certified by TMDB.
      </p>
    </article>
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
