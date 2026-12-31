import { useEffect, useId, useState } from 'react';
import { api } from '../api.js';
import { TIME_FITS, reasonsFor } from '../problems.js';
import { t } from '../i18n.js';

function seasonName(n) {
  return n === 0 ? t('Specials') : t('Season {n}', { n });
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
    if (!Number.isInteger(n) || n < 0) {
      throw new Error(what === 'season' ? t('The season is a number.') : t('The episode is a number.'));
    }
    return n;
  };

  const send = async (e) => {
    e.preventDefault();
    if (!type) {
      setError(t("Pick what's wrong."));
      return;
    }
    if (reason?.noteNeeded && !note.trim()) {
      setError(t("Say a few words about what's wrong."));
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
        <legend className="text-sm font-medium">{t("What's wrong with {title}?", { title })}</legend>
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
            {t('Season')}
            <select className="field mt-1" value={season} onChange={(e) => { setSeason(e.target.value); setEpisode(''); }}>
              <option value="">{t('Whole show')}</option>
              {seasons.map((s) => <option key={s.season} value={String(s.season)}>{seasonName(s.season)}</option>)}
            </select>
          </label>
          {season !== '' && (
            <label className="flex min-w-0 flex-col text-sm text-zinc-300">
              {t('Episode')}
              <select className="field mt-1 max-w-full" value={episode} onChange={(e) => setEpisode(e.target.value)}>
                <option value="">{t('Whole season')}</option>
                {episodes.map((ep) => (
                  <option key={ep.episode} value={String(ep.episode)}>
                    {ep.episode}. {ep.has_file
                      ? ep.title || t('Episode {n}', { n: ep.episode })
                      : t('{title} (not on the server)', { title: ep.title || t('Episode {n}', { n: ep.episode }) })}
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
            {t('Season (optional)')}
            <input className="field mt-1 w-28" inputMode="numeric" value={season} onChange={(e) => setSeason(e.target.value)} />
          </label>
          <label className="flex flex-col text-sm text-zinc-300">
            {t('Episode (optional)')}
            <input className="field mt-1 w-28" inputMode="numeric" value={episode} onChange={(e) => setEpisode(e.target.value)} />
          </label>
        </div>
      )}
      {timeFits && (
        <label className="block text-sm text-zinc-300">
          {t('When does it happen? (optional)')}
          <input className="field mt-1" placeholder="1:12:30" maxLength={200} value={at}
            onChange={(e) => setAt(e.target.value)} />
          <span className="mt-1 block text-xs text-zinc-500">
            {kind === 'tv'
              ? t('A time like 1:12:30, or words like “the whole episode”.')
              : t('A time like 1:12:30, or words like “the whole movie”.')}
          </span>
        </label>
      )}
      <label className="block text-sm text-zinc-300">
        {reason?.noteNeeded ? t("What's wrong?") : t('Anything else? (optional)')}
        <textarea className="field mt-1" rows={2} maxLength={1000} value={note} onChange={(e) => setNote(e.target.value)} />
      </label>
      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      <div className="flex flex-wrap gap-2">
        <button className="btn min-h-10 min-w-0 flex-auto leading-tight sm:flex-none" disabled={busy || !reasons}>{t('Send report')}</button>
        <button type="button" className="btn-quiet min-h-10 min-w-0 flex-auto leading-tight sm:flex-none" onClick={onCancel}>{t('Never mind')}</button>
      </div>
    </form>
  );
}
