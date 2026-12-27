import { useCallback, useEffect, useState } from 'react';
import { Link, useParams } from 'react-router';
import { api } from '../api.js';
import { localDate, requestedNotice, titlePath } from '../kinds.js';
import { BackButton, BigPicture, Status } from './Title.jsx';
import { PosterGrid } from '../components/Posters.jsx';

const STATE_WORD = { available: 'On the server', partial: 'Partly here', requested: 'Requested' };
// "Only missing" keeps these: not on the server, not asked for, or not
// checked yet (a show whose TVDB number isn't known yet).
const MISSING = new Set(['none', 'unknown']);

function longDate(iso) {
  return localDate(iso).toLocaleDateString(undefined, { year: 'numeric', month: 'long', day: 'numeric' });
}

function age(born, until) {
  const b = localDate(born);
  const u = until ? localDate(until) : new Date();
  let years = u.getFullYear() - b.getFullYear();
  if (u.getMonth() < b.getMonth() || (u.getMonth() === b.getMonth() && u.getDate() < b.getDate())) years -= 1;
  return years;
}

function lifeLines(p) {
  const lines = [];
  if (p.born) {
    let line = `Born ${longDate(p.born)}`;
    if (p.place) line += ` in ${p.place}`;
    if (!p.died) line += ` (age ${age(p.born)})`;
    lines.push(line);
  } else if (p.place) {
    lines.push(`Born in ${p.place}`);
  }
  if (p.died) lines.push(`Died ${longDate(p.died)}${p.born ? ` (aged ${age(p.born, p.died)})` : ''}`);
  return lines;
}

// One title in a group: poster and name open its page; the bottom is
// Request, Notify me, a way to its seasons, or where it stands.
function Credit({ item, busy, onRequest }) {
  const to = titlePath(item);
  let action;
  if (item.kind === 'tv') {
    action =
      item.state === 'available' ? (
        <Status className="h-10 w-full">{STATE_WORD.available}</Status>
      ) : (
        <Link to={to} className="btn-card flex h-10 w-full items-center justify-center" aria-label={`Seasons of ${item.title}`}>
          Seasons
        </Link>
      );
  } else if (item.state === 'none') {
    action = (
      <button className="btn-card h-10 w-full" disabled={busy} aria-label={`Request ${item.title}`} onClick={() => onRequest(item)}>
        Request
      </button>
    );
  } else if (item.joinable) {
    action = (
      <button className="btn-card h-10 w-full" disabled={busy} aria-label={`Notify me about ${item.title}`} onClick={() => onRequest(item)}>
        Notify me
      </button>
    );
  } else {
    action = <Status className="h-10 w-full">{STATE_WORD[item.state] || 'Requested'}</Status>;
  }
  return (
    <li className="flex min-w-0 flex-col gap-1">
      <Link to={to} className="group block">
        {item.poster ? (
          <img src={item.poster} alt="" loading="lazy" className="aspect-[2/3] w-full rounded-sm object-cover" />
        ) : (
          <div className="flex aspect-[2/3] w-full items-center justify-center rounded-sm bg-zinc-800 p-2 text-center text-xs text-zinc-500" aria-hidden="true">
            {item.title}
          </div>
        )}
        <div className="mt-1 line-clamp-2 h-10 text-sm leading-5 group-hover:underline" title={item.title}>{item.title}</div>
      </Link>
      <div className="h-4 truncate text-xs leading-4 text-zinc-500" title={item.role || undefined}>
        {[item.year || 'Coming', item.role].filter(Boolean).join(' · ')}
      </div>
      {/* Shows partly on the server say so above their button. */}
      <div className="h-4 truncate text-xs leading-4 text-zinc-500">
        {item.kind === 'tv' && item.state !== 'none' && item.state !== 'unknown' && item.state !== 'available' ? STATE_WORD[item.state] : ''}
      </div>
      <div className="mt-auto">{action}</div>
    </li>
  );
}

export function Bio({ text }) {
  const [open, setOpen] = useState(false);
  if (!text) return null;
  const long = text.length > 400;
  return (
    <div className="max-w-3xl space-y-1">
      <p className={`whitespace-pre-line leading-relaxed text-zinc-200 ${long && !open ? 'line-clamp-4' : ''}`}>{text}</p>
      {long && (
        <button type="button" className="inline-flex min-h-11 items-center text-sm text-amber-300 hover:underline" aria-expanded={open}
          onClick={() => setOpen((o) => !o)}>
          {open ? 'Less' : 'More'}
        </button>
      )}
    </div>
  );
}

function Details({ id }) {
  const [p, setP] = useState(null);
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);
  const [onlyMissing, setOnlyMissing] = useState(false);

  const load = useCallback(async () => {
    try {
      setP(await api(`/person/${id}`));
      setError(null);
    } catch (err) {
      setError(err.message);
    }
  }, [id]);

  useEffect(() => {
    load();
  }, [load]);

  const request = async (item) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      setNotice(requestedNotice(await api('/requests', { method: 'POST', body: { kind: 'movie', tmdb_id: item.tmdb_id } })));
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  if (!p) {
    return (
      <div className="space-y-4">
        <BackButton />
        {error ? <p role="alert" className="text-sm text-red-400">{error}</p> : <p className="text-sm text-zinc-400">Loading…</p>}
      </div>
    );
  }

  const groups = p.credits.map((g) => ({ ...g, shown: onlyMissing ? g.items.filter((i) => MISSING.has(i.state)) : g.items }));
  return (
    <article className="space-y-8">
      <BackButton />
      <div className="grid grid-cols-[7rem_minmax(0,1fr)] gap-x-4 gap-y-4 sm:grid-cols-[10rem_minmax(0,1fr)] md:grid-cols-[12rem_minmax(0,1fr)] md:gap-x-6 xl:grid-cols-[15rem_minmax(0,1fr)] xl:gap-x-8">
        <div className="md:row-span-2">
          <BigPicture src={p.photo} alt={`Photo of ${p.name}`} />
        </div>
        <div className="min-w-0 space-y-1">
          <h1 className="text-2xl font-semibold leading-tight">{p.name}</h1>
          {p.known_for && <p className="text-sm text-zinc-400">Known for {p.known_for.toLowerCase()}</p>}
          {lifeLines(p).map((line) => (
            <p key={line} className="text-sm text-zinc-400">{line}</p>
          ))}
        </div>
        <div className="col-span-2 space-y-4 md:col-span-1 md:col-start-2">
          <Bio text={p.bio} />
          <div className="flex flex-wrap gap-2">
            <a className="btn-quiet inline-flex h-10 items-center" href={`https://www.themoviedb.org/person/${p.id}`} target="_blank" rel="noreferrer">TMDB</a>
            {p.imdb_id && (
              <a className="btn-quiet inline-flex h-10 items-center" href={`https://www.imdb.com/name/${p.imdb_id}/`} target="_blank" rel="noreferrer">IMDb</a>
            )}
          </div>
        </div>
      </div>
      <div className="flex flex-wrap items-center gap-4">
        <label className="flex min-h-[44px] items-center gap-2 text-sm">
          <input type="checkbox" role="switch" checked={onlyMissing} onChange={(e) => setOnlyMissing(e.target.checked)} />
          Only missing
        </label>
        {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
        {notice && <p role="status" className="text-sm text-emerald-400">{notice}</p>}
      </div>
      {p.server_note && <p className="text-xs text-zinc-500">{p.server_note}</p>}
      {groups.length === 0 && <p className="text-sm text-zinc-400">TMDB lists nothing they were in or made yet.</p>}
      {groups.map((g) => (
        <section key={g.id} aria-label={g.title}>
          <h2 className="mb-3 text-lg font-medium">
            {g.title} <span className="text-sm font-normal text-zinc-500">({onlyMissing ? `${g.shown.length} of ${g.count}` : g.count})</span>
          </h2>
          {g.shown.length === 0 ? (
            <p className="text-sm text-zinc-500">Nothing missing here.</p>
          ) : (
            <PosterGrid>
              {g.shown.map((item) => (
                <Credit key={`${item.kind}-${item.tmdb_id}`} item={item} busy={busy} onRequest={request} />
              ))}
            </PosterGrid>
          )}
        </section>
      ))}
      <p className="text-xs text-zinc-500">
        Details come from TMDB. This product uses the TMDB API but is not endorsed or certified by TMDB.
      </p>
    </article>
  );
}

export default function PersonPage() {
  const { id } = useParams();
  return <Details key={id} id={id} />;
}
