import { useEffect, useId, useState } from 'react';
import { api } from '../api.js';
import { TIME_FITS, onServer, reasonsFor } from '../problems.js';

function seasonName(n) {
  return n === 0 ? 'Specials' : `Season ${n}`;
}

// The form for telling an admin something is wrong. `target` is either
// { request_id } or what a page knows about something on the server
// ({ kind, tmdb_id } and so on); the server looks up the title itself.
// For TV, `tvdbId` (or target.tvdb_id) fills in the season and episode
// pickers from Sonarr.
export function ReportProblem({ kind, title, target, tvdbId, onDone, onCancel }) {
  const id = useId();
  const [reasons, setReasons] = useState(null);
  const [type, setType] = useState('');
  const [note, setNote] = useState('');
  const [at, setAt] = useState('');
  const show = kind === 'tv' ? tvdbId || target.tvdb_id : null;
  // [{ season, episodes }], or false when Sonarr can't say (then type the numbers).
  const [seasons, setSeasons] = useState(kind === 'tv' && !show ? false : null);
  const [season, setSeason] = useState('');
  const [episode, setEpisode] = useState('');
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api('/problems/types')
      .then((all) => setReasons(reasonsFor(all, kind)))
      .catch((err) => setError(err.message));
  }, [kind]);

  useEffect(() => {
    if (!show) return;
    api(`/problems/episodes?tvdb_id=${show}`)
      .then((got) => setSeasons(got.length ? got : false))
      .catch(() => setSeasons(false));
  }, [show]);

  const reason = reasons?.find((r) => r.type === type);
  const timeFits = (kind === 'movie' || kind === 'tv') && TIME_FITS.includes(type);
  const episodes = seasons ? seasons.find((s) => String(s.season) === season)?.episodes || [] : [];

  const number = (text, what) => {
    if (!text.trim()) return null;
    const n = Number(text);
    if (!Number.isInteger(n) || n < 0) throw new Error(`The ${what} is a number.`);
    return n;
  };

  const send = async (e) => {
    e.preventDefault();
    if (!type) {
      setError("Pick what's wrong.");
      return;
    }
    if (reason?.noteNeeded && !note.trim()) {
      setError("Say a few words about what's wrong.");
      return;
    }
    const body = { ...target, type, note: note.trim() || null };
    // A time or words; the server tidies a time and keeps words as typed.
    if (timeFits && at.trim()) body.at = at.trim();
    if (kind === 'tv') {
      try {
        const s = number(season, 'season');
        const ep = s === null ? null : number(episode, 'episode');
        if (s !== null) body.season = s;
        if (ep !== null) body.episode = ep;
      } catch (err) {
        setError(err.message);
        return;
      }
    }
    setBusy(true);
    setError(null);
    try {
      onDone(await api('/problems', { method: 'POST', body }));
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={send} className="mt-2 w-full space-y-3 rounded-md border border-zinc-800 p-3">
      <fieldset>
        <legend className="text-sm font-medium">What's wrong with {title}?</legend>
        {reasons && (
          <div className="mt-2 grid gap-1 sm:grid-cols-2">
            {reasons.map((r) => (
              <label key={r.type}
                className="flex min-h-11 cursor-pointer items-center gap-3 rounded-md px-2 text-sm hover:bg-zinc-800">
                <input type="radio" name={`reason-${id}`} value={r.type} checked={type === r.type}
                  onChange={() => { setType(r.type); setError(null); }} className="size-4 shrink-0 accent-amber-400" />
                {r.label}
              </label>
            ))}
          </div>
        )}
      </fieldset>
      {kind === 'tv' && seasons && (
        <div className="flex flex-wrap gap-3">
          <label className="flex flex-col text-sm text-zinc-300">
            Season
            <select className="field mt-1" value={season} onChange={(e) => { setSeason(e.target.value); setEpisode(''); }}>
              <option value="">Whole show</option>
              {seasons.map((s) => <option key={s.season} value={String(s.season)}>{seasonName(s.season)}</option>)}
            </select>
          </label>
          {season !== '' && (
            <label className="flex min-w-0 flex-col text-sm text-zinc-300">
              Episode
              <select className="field mt-1 max-w-full" value={episode} onChange={(e) => setEpisode(e.target.value)}>
                <option value="">Whole season</option>
                {episodes.map((ep) => (
                  <option key={ep.episode} value={String(ep.episode)}>
                    {ep.episode}. {ep.title || `Episode ${ep.episode}`}{ep.has_file ? '' : ' (not on the server)'}
                  </option>
                ))}
              </select>
            </label>
          )}
        </div>
      )}
      {kind === 'tv' && seasons === false && (
        <div className="flex flex-wrap gap-3">
          <label className="flex flex-col text-sm text-zinc-300">
            Season (optional)
            <input className="field mt-1 w-28" inputMode="numeric" value={season} onChange={(e) => setSeason(e.target.value)} />
          </label>
          <label className="flex flex-col text-sm text-zinc-300">
            Episode (optional)
            <input className="field mt-1 w-28" inputMode="numeric" value={episode} onChange={(e) => setEpisode(e.target.value)} />
          </label>
        </div>
      )}
      {timeFits && (
        <label className="block text-sm text-zinc-300">
          When does it happen? (optional)
          <input className="field mt-1" placeholder="1:12:30" maxLength={200} value={at}
            onChange={(e) => setAt(e.target.value)} />
          <span className="mt-1 block text-xs text-zinc-500">
            A time like 1:12:30, or words like “the whole {kind === 'tv' ? 'episode' : 'movie'}”.
          </span>
        </label>
      )}
      <label className="block text-sm text-zinc-300">
        {reason?.noteNeeded ? "What's wrong?" : 'Anything else? (optional)'}
        <textarea className="field mt-1" rows={2} maxLength={1000} value={note} onChange={(e) => setNote(e.target.value)} />
      </label>
      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      <div className="flex flex-wrap gap-2">
        <button className="btn h-10 flex-auto whitespace-nowrap sm:flex-none" disabled={busy || !reasons}>Send report</button>
        <button type="button" className="btn-quiet h-10 flex-auto whitespace-nowrap sm:flex-none" onClick={onCancel}>Never mind</button>
      </div>
    </form>
  );
}

// "Report a problem" for a page about something (a movie, a show, a book,
// an issue). Shows nothing until it's on the server.
export function ReportButton({ item, className = 'btn-quiet h-10' }) {
  const [open, setOpen] = useState(false);
  const [sent, setSent] = useState(false);
  const target = onServer(item);
  if (!target) return null;
  return (
    <>
      {!open && (
        <button type="button" className={className} onClick={() => { setOpen(true); setSent(false); }}>
          Report a problem
        </button>
      )}
      {sent && <p role="status" className="w-full text-sm text-emerald-400">Thanks. An admin will look at it.</p>}
      {open && (
        <div className="w-full">
          <ReportProblem kind={target.kind} title={item.title} target={target}
            onCancel={() => setOpen(false)} onDone={() => { setOpen(false); setSent(true); }} />
        </div>
      )}
    </>
  );
}
