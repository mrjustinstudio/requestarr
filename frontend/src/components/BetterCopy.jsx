import { useEffect, useId, useState } from 'react';
import { api } from '../api.js';
import { onServer } from '../problems.js';
import { betterNotice } from '../better.js';
import { useRights } from '../setUp.js';
import { t, tp } from '../i18n.js';

function seasonName(n) {
  return n === 0 ? t('Specials') : t('Season {n}', { n });
}

// "Get a better copy" of a movie, or of a show's episodes, that's on the
// server: what's wrong with it, and for a show the season and episodes
// (none ticked: every episode there). An admin approves it unless the
// profile auto-approves; then the copy there is deleted and another found.
export function BetterCopy({ kind, title, tmdbId, tvdbId, onDone, onCancel }) {
  const id = useId();
  const [choices, setChoices] = useState(null);
  const [reason, setReason] = useState('');
  const [note, setNote] = useState('');
  // [{ season, episodes }] with only what's on the server.
  const [seasons, setSeasons] = useState(kind === 'tv' ? null : []);
  const [season, setSeason] = useState('');
  const [picked, setPicked] = useState([]);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api('/requests/better').then(setChoices).catch((err) => setError(err.message));
  }, []);

  useEffect(() => {
    if (kind !== 'tv' || !tvdbId) return;
    api(`/problems/episodes?tvdb_id=${tvdbId}`)
      .then((got) => {
        const there = got
          .map((s) => ({ season: s.season, episodes: s.episodes.filter((e) => e.has_file) }))
          .filter((s) => s.episodes.length);
        setSeasons(there);
        if (there.length) setSeason(String(there[there.length - 1].season));
      })
      .catch((err) => setError(err.message));
  }, [kind, tvdbId]);

  const chosen = choices?.reasons.find((r) => r.type === reason);
  const episodes = seasons?.find((s) => String(s.season) === season)?.episodes || [];
  const none = choices && choices.left === 0;

  const tick = (n) => setPicked((p) => (p.includes(n) ? p.filter((x) => x !== n) : [...p, n].sort((a, b) => a - b)));

  const send = async (e) => {
    e.preventDefault();
    if (!reason) {
      setError(t("Pick what's wrong."));
      return;
    }
    if (chosen?.note_needed && !note.trim()) {
      setError(t("Say a few words about what's wrong."));
      return;
    }
    const body = { kind, reason, note: note.trim() || null };
    if (kind === 'movie') body.tmdb_id = tmdbId;
    else {
      if (season === '') {
        setError(t('Pick a season.'));
        return;
      }
      Object.assign(body, { tvdb_id: tvdbId, season: Number(season), episodes: picked });
    }
    setBusy(true);
    setError(null);
    try {
      onDone(await api('/requests/better', { method: 'POST', body }));
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={send} className="mt-2 w-full space-y-3 rounded-md border border-zinc-800 p-3">
      <fieldset>
        <legend className="text-sm font-medium">{t("What's wrong with the copy of {title} on the server?", { title })}</legend>
        {choices && (
          <div className="mt-2 grid gap-1 sm:grid-cols-2">
            {choices.reasons.map((r) => (
              <label key={r.type} className="flex min-h-11 cursor-pointer items-center gap-3 rounded-md px-2 text-sm hover:bg-zinc-800">
                <input type="radio" name={`better-${id}`} value={r.type} checked={reason === r.type}
                  onChange={() => { setReason(r.type); setError(null); }} className="size-4 shrink-0 accent-amber-400" />
                {r.label}
              </label>
            ))}
          </div>
        )}
      </fieldset>
      {kind === 'tv' && seasons && seasons.length > 0 && (
        <div className="space-y-2">
          <label className="flex flex-col text-sm text-zinc-300">
            {t('Season')}
            <select className="field mt-1 w-48" value={season} onChange={(e) => { setSeason(e.target.value); setPicked([]); }}>
              {seasons.map((s) => <option key={s.season} value={String(s.season)}>{seasonName(s.season)}</option>)}
            </select>
          </label>
          <fieldset>
            <legend className="text-sm text-zinc-300">{t('Episodes')}</legend>
            <p className="text-xs text-zinc-500">{t('Tick the bad ones, or none for the whole season.')}</p>
            <div className="mt-1 grid max-h-64 grid-cols-1 gap-1 overflow-y-auto sm:grid-cols-2">
              {episodes.map((ep) => (
                <label key={ep.episode} className="flex min-h-11 min-w-0 cursor-pointer items-center gap-3 rounded-md px-2 text-sm hover:bg-zinc-800">
                  <input type="checkbox" checked={picked.includes(ep.episode)} onChange={() => tick(ep.episode)}
                    className="size-4 shrink-0 accent-amber-400" />
                  <span className="min-w-0 truncate">{ep.episode}. {ep.title || t('Episode {n}', { n: ep.episode })}</span>
                </label>
              ))}
            </div>
          </fieldset>
        </div>
      )}
      {kind === 'tv' && seasons && seasons.length === 0 && (
        <p className="text-sm text-zinc-400">{t('Sonarr has no episodes of this show on the server.')}</p>
      )}
      <label className="block text-sm text-zinc-300">
        {chosen?.note_needed ? t("What's wrong?") : t('Anything else? (optional)')}
        <textarea className="field mt-1" rows={2} maxLength={1000} value={note} onChange={(e) => setNote(e.target.value)} />
      </label>
      <p className="text-xs text-zinc-500">
        {none
          ? tp(choices.per_day, "You've asked for your {n} better copy for today.", "You've asked for your {n} better copies for today.")
          : t('The copy there is deleted and another is looked for. Until one lands, it won’t be on the server.')}
      </p>
      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      <div className="flex flex-wrap gap-2">
        <button className="btn h-10 flex-auto whitespace-nowrap sm:flex-none" disabled={busy || !choices || none}>
          {t('Ask for a better copy')}
        </button>
        <button type="button" className="btn-quiet h-10 flex-auto whitespace-nowrap sm:flex-none" onClick={onCancel}>{t('Never mind')}</button>
      </div>
    </form>
  );
}

// "Get a better copy" for a movie's or a show's page. Shows nothing until
// some of it is on the server.
export function BetterCopyButton({ item, onAsked, className = 'btn-quiet h-10' }) {
  const [open, setOpen] = useState(false);
  const [notice, setNotice] = useState(null);
  const { better } = useRights();
  const target = onServer(item);
  if (!target || !better || !['movie', 'tv'].includes(target.kind)) return null;
  return (
    <>
      {!open && (
        <button type="button" className={className} onClick={() => { setOpen(true); setNotice(null); }}>
          {t('Get a better copy')}
        </button>
      )}
      {notice && <p role="status" className="w-full text-sm text-emerald-400">{notice}</p>}
      {open && (
        <div className="w-full">
          <BetterCopy kind={target.kind} title={item.title} tmdbId={item.tmdb_id} tvdbId={item.tvdb_id}
            onCancel={() => setOpen(false)}
            onDone={(req) => { setOpen(false); setNotice(betterNotice(req)); onAsked?.(req); }} />
        </div>
      )}
    </>
  );
}
