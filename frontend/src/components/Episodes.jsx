import { useCallback, useEffect, useState } from 'react';
import { api } from '../api.js';
import { requestedNotice } from '../kinds.js';
import StatusBadge from './StatusBadge.jsx';
import { t, tp } from '../i18n.js';
import { dateText } from '../dates.js';
import { LoadingLines } from './PageStates.jsx';
import { AskSubtitles, SubtitlesLine } from './Subtitles.jsx';
import { subtitlesNotice, useSubtitlesOn } from '../subtitles.js';

// "Mar 8, 2009" from "2009-03-08", without moving a day for time zones.
function airDay(day) {
  return dateText(new Date(`${day}T12:00:00`));
}

// A show's episodes, one season at a time, each with its own badge. Tick
// episodes to ask for just those, or ask for the missing ones of a season
// or of the whole show. Episodes someone else asked for can be ticked too:
// that adds you to their request.
export default function Episodes({ item, onAsked }) {
  const numbers = (item.seasons || []).map((s) => s.number);
  const [season, setSeason] = useState(null);
  const [page, setPage] = useState(null);
  const [picked, setPicked] = useState([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  // Subtitles through Bazarr: each episode's languages, read on their own
  // so the season never waits on Bazarr; the episode being asked about.
  const subtitlesOn = useSubtitlesOn();
  const [subs, setSubs] = useState(null);
  const [asking, setAsking] = useState(null);

  const fetchSeason = useCallback(
    (n) => api(`/title/tvdb/${item.tvdb_id}/season/${n}${item.tmdb_id ? `?tmdb_id=${item.tmdb_id}` : ''}`),
    [item.tvdb_id, item.tmdb_id],
  );

  useEffect(() => {
    if (season === null) return undefined;
    // A slow answer for a season no longer shown is dropped.
    let live = true;
    fetchSeason(season)
      .then((got) => live && setPage(got))
      .catch((err) => live && setError(err.message));
    return () => {
      live = false;
    };
  }, [season, fetchSeason]);

  // Only a season with episodes on the server: Bazarr has nothing else.
  const seasonOn = (item.seasons || []).some((s) => s.number === season && s.state && s.state !== 'none');
  useEffect(() => {
    if (season === null || !subtitlesOn || !seasonOn || !item.tvdb_id) return undefined;
    let live = true;
    api(`/subtitles/tv/${item.tvdb_id}/season/${season}`)
      .then((got) => live && setSubs(got?.episodes || null))
      .catch(() => live && setSubs(null));
    return () => {
      live = false;
    };
  }, [season, subtitlesOn, seasonOn, item.tvdb_id]);

  // Another season starts empty; the same one again closes it.
  const choose = (n) => {
    setPage(null);
    setPicked([]);
    setError(null);
    setSubs(null);
    setAsking(null);
    setSeason(season === n ? null : n);
  };

  if (!item.tvdb_id || !item.requestable || numbers.length === 0) return null;

  const ask = async (extra) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      setNotice(requestedNotice(await api('/requests', { method: 'POST', body: { kind: 'tv', tvdb_id: item.tvdb_id, ...extra } })));
      setPicked([]);
      if (season !== null) setPage(await fetchSeason(season));
      onAsked?.();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const askSubtitles = async (episode, { language, problem }) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const req = await api('/requests', {
        method: 'POST',
        body: { kind: 'subtitles', tvdb_id: item.tvdb_id, subtitles: { media: 'episode', season, episode, language, problem } },
      });
      setAsking(null);
      setNotice(subtitlesNotice(req));
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const tickable = (e) => e.free || e.joinable;
  const toggle = (n) => setPicked((p) => (p.includes(n) ? p.filter((x) => x !== n) : [...p, n].sort((a, b) => a - b)));
  const fresh = page ? picked.filter((n) => page.episodes.find((e) => e.episode === n)?.free) : [];
  const pickLabel = fresh.length === 0 && picked.length > 0
    ? t('Notify me')
    : picked.length === 0
      ? t('Request episodes')
      : tp(picked.length, 'Request episode', 'Request {n} episodes');

  return (
    <section aria-labelledby="episodes-title" className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <h2 id="episodes-title" className="mr-2 text-lg font-semibold">{t('Episodes')}</h2>
        {numbers.map((n) => (
          <button key={n} type="button" aria-pressed={season === n} aria-label={t('Season {n} episodes', { n })}
            className={`h-9 rounded-md border px-3 text-sm ${season === n ? 'border-emerald-500 text-emerald-300' : 'border-zinc-700 text-zinc-300'}`}
            onClick={() => choose(n)}>
            {t('Season {n}', { n })}
          </button>
        ))}
        <button type="button" className="btn-quiet h-9" disabled={busy} onClick={() => ask({ missing: 'all' })}>
          {t('All missing episodes')}
        </button>
      </div>
      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      {notice && <p role="status" className="text-sm text-emerald-400">{notice}</p>}
      {season !== null && !page && !error && <LoadingLines label={t('Loading season {season}…', { season })} count={4} />}
      {page && (
        <div className="space-y-3">
          {page.episodes.length === 0 ? (
            <p className="text-sm text-zinc-400">{t('No episodes are listed for season {season} yet.', { season })}</p>
          ) : (
            <ul className="divide-y divide-zinc-800 rounded-md border border-zinc-800" aria-label={t('Season {n} episodes', { n: season })}>
              {page.episodes.map((e) => (
                <li key={e.episode} className="flex flex-wrap items-center gap-x-3 gap-y-1 px-3 py-2">
                  <input type="checkbox" disabled={!tickable(e) || busy} checked={picked.includes(e.episode)}
                    onChange={() => toggle(e.episode)} aria-label={e.title ? t('Episode {n}: {title}', { n: e.episode, title: e.title }) : t('Episode {n}: no title yet', { n: e.episode })} />
                  <span className="w-6 shrink-0 text-right text-sm tabular-nums text-zinc-400">{e.episode}</span>
                  <span className="min-w-0 flex-1 truncate text-sm">{e.title || t('Episode {n}', { n: e.episode })}</span>
                  {e.air_date && <span className="hidden shrink-0 text-xs text-zinc-500 sm:inline">{airDay(e.air_date)}</span>}
                  <StatusBadge kind="tv" badge={e.badge} className="shrink-0" />
                  {subs?.[e.episode] && (
                    <div className="basis-full space-y-2 pl-[3.25rem]">
                      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                        <SubtitlesLine info={subs[e.episode]} none />
                        {asking !== e.episode && (
                          <button type="button" className="text-xs text-amber-300 underline" disabled={busy}
                            aria-label={t('Ask about subtitles for episode {n}', { n: e.episode })}
                            onClick={() => { setAsking(e.episode); setNotice(null); }}>
                            {t('Ask about subtitles')}
                          </button>
                        )}
                      </div>
                      {asking === e.episode && (
                        <AskSubtitles have={subs[e.episode].have} missing={subs[e.episode].missing} busy={busy}
                          label={t('Ask for subtitles for episode {n}', { n: e.episode })}
                          onSend={(ask) => askSubtitles(e.episode, ask)} onCancel={() => setAsking(null)} />
                      )}
                    </div>
                  )}
                </li>
              ))}
            </ul>
          )}
          <div className="flex flex-wrap gap-2">
            <button type="button" className="btn h-10" disabled={busy || picked.length === 0}
              onClick={() => ask({ episodes: { [season]: picked } })}>
              {pickLabel}
            </button>
            <button type="button" className="btn-quiet h-10" disabled={busy || page.missing === 0}
              onClick={() => ask({ missing: season })}>
              {page.missing ? t('Missing this season ({n})', { n: page.missing }) : t('Missing this season')}
            </button>
          </div>
        </div>
      )}
    </section>
  );
}
