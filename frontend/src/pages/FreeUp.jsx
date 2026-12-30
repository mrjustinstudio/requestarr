import { useCallback, useEffect, useState } from 'react';
import { api } from '../api.js';
import { bytes } from '../freeUp.js';
import { whenText } from '../dates.js';
import { t } from '../i18n.js';
import { imageSrc } from '../pictures.js';

// Ready to free up (admins): what people said is no longer needed, and
// suggestions. Freeing one up has Radarr or Sonarr stop looking for it and
// delete its files; nothing happens until an admin says so here.

function watchedLine(w, kind) {
  if (kind === 'movie') {
    return w.state === 'watched' ? t('{name} watched it', { name: w.name }) : t('{name} is partway', { name: w.name });
  }
  const vars = { name: w.name, episodes: w.episodes, of: w.of };
  if (w.state === 'watched') {
    return w.of
      ? t('{name} watched all {episodes} of {of} episodes', vars)
      : t('{name} watched all {episodes} episodes', vars);
  }
  return w.of
    ? t('{name} is partway ({episodes} of {of} episodes)', vars)
    : t('{name} is partway ({episodes} episodes)', vars);
}

// "Freed up Dune (4.0 GB), by Sam, 2 days ago" for Decided lately.
function doneLine(d) {
  const size = d.status === 'freed' ? bytes(d.size) : null;
  let line;
  if (d.status !== 'freed') line = t('Kept {title}', { title: d.label });
  else if (size) line = t('Freed up {title} ({size})', { title: d.label, size });
  else line = t('Freed up {title}', { title: d.label });
  if (d.by) line = t('{line}, by {name}', { line, name: d.by });
  if (d.at) line = t('{line}, {when}', { line, when: whenText(d.at) });
  return line;
}

function Entry({ entry, busy, onDecide }) {
  const [confirming, setConfirming] = useState(false);
  const size = bytes(entry.size);
  const app = entry.kind === 'tv' ? 'Sonarr' : 'Radarr';
  return (
    <li className="border-t border-zinc-800 py-3 first:border-t-0">
      <div className="grid grid-cols-[3rem_minmax(0,1fr)] gap-3 sm:grid-cols-[3rem_minmax(0,1fr)_auto]">
        {entry.poster ? (
          <img src={imageSrc(entry.poster)} alt="" className="w-12 rounded" loading="lazy" />
        ) : (
          <div className="aspect-[2/3] w-12 rounded bg-zinc-800" aria-hidden="true" />
        )}
        <div className="min-w-0 space-y-1 text-sm">
          <h3 className="font-medium">{entry.label}</h3>
          <p className="text-zinc-400">{size ? t('{size} on the server', { size }) : t('Size unknown')}</p>
          <p>
            {entry.requested_by.length
              ? t('Asked for by {names}', { names: entry.requested_by.join(', ') })
              : t('Nobody asked for it here')}
          </p>
          {entry.reason === 'along' && <p>{t('Finished on Watch as you go')}</p>}
          {entry.asked_by.length > 0 && (
            <p>
              {t('No longer needed, says {names}', {
                names: entry.asked_by.map((a) => `${a.name} (${whenText(a.at)})`).join(', '),
              })}
            </p>
          )}
          {entry.watched.length > 0 ? (
            <ul aria-label={t('Who watched {title}', { title: entry.label })} className="text-zinc-300">
              {entry.watched.map((w) => (
                <li key={w.id}>
                  {t('{watched}, last {when}', { watched: watchedLine(w, entry.kind), when: whenText(w.last) })}
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-zinc-400">{t('Nobody has watched it on Plex.')}</p>
          )}
          {entry.error && <p className="text-red-400">{t('Last try: {error}', { error: entry.error })}</p>}
        </div>
        <div className="col-span-2 flex flex-wrap gap-2 sm:col-span-1 sm:flex-col">
          {confirming ? (
            <div role="group" aria-label={t('Free up {title}?', { title: entry.label })} className="space-y-2 text-sm sm:w-56">
              <p>
                {size
                  ? t('{app} stops looking for it, then deletes its files ({size}).', { app, size })
                  : t('{app} stops looking for it, then deletes its files.', { app })}
              </p>
              <button className="btn h-10 w-full" disabled={busy} onClick={() => onDecide(entry, 'free')}>
                {t('Yes, free it up')}
              </button>
              <button className="btn-quiet h-10 w-full" onClick={() => setConfirming(false)}>{t('Cancel')}</button>
            </div>
          ) : (
            <>
              <button className="btn h-10 w-36" disabled={busy} aria-label={t('Free up {title}', { title: entry.label })}
                onClick={() => setConfirming(true)}>
                {t('Free up')}
              </button>
              <button className="btn-quiet h-10 w-36" disabled={busy} aria-label={t('Keep {title}', { title: entry.label })}
                onClick={() => onDecide(entry, 'keep')}>
                {t('Keep')}
              </button>
            </>
          )}
        </div>
      </div>
    </li>
  );
}

export default function FreeUp() {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    api('/free-ups')
      .then(setData)
      .catch((err) => setError(err.message));
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const decide = async (entry, action) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const got = entry.suggested
        ? await api('/free-ups/suggested', {
            method: 'POST',
            body: { kind: entry.kind, tmdb_id: entry.tmdb_id, tvdb_id: entry.tvdb_id, action },
          })
        : await api(`/free-ups/${entry.id}/${action}`, { method: 'POST' });
      const back = bytes(got.size);
      let words;
      if (action !== 'free') words = t('Kept {title}.', { title: entry.label });
      else if (back) words = t('Freed up {title}: {size} back.', { title: entry.label, size: back });
      else words = t('Freed up {title}.', { title: entry.label });
      setNotice(words);
      load();
    } catch (err) {
      setError(err.message);
      load();
    } finally {
      setBusy(false);
    }
  };

  const suggest = async (on) => {
    try {
      await api('/free-ups/settings', { method: 'PUT', body: { suggest: on } });
      load();
    } catch (err) {
      setError(err.message);
    }
  };

  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-semibold leading-tight">{t('Free up space')}</h1>
      <div className="card space-y-3">
        <h2 className="text-lg font-medium">{t('Ready to free up')}</h2>
        <p className="max-w-3xl text-sm text-zinc-400">
          {t('Movies, shows and seasons people said are no longer needed. Nothing is removed until you free it up here: then Radarr or Sonarr stops looking for it and deletes its files, and anyone can ask for it again later.')}
        </p>
        {data?.warnings.map((w) => (
          <p key={w} role="note" className="text-sm text-amber-300">{w}</p>
        ))}
        {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
        {notice && <p role="status" className="text-sm text-emerald-400">{notice}</p>}
        {data && data.waiting.length === 0 && <p className="text-sm text-zinc-400">{t('Nothing waits to be freed up.')}</p>}
        {data && data.waiting.length > 0 && (
          <ul aria-label={t('Waiting to be freed up')}>
            {data.waiting.map((e) => <Entry key={e.id} entry={e} busy={busy} onDecide={decide} />)}
          </ul>
        )}
      </div>
      {data && (
        <section aria-labelledby="suggested-title" className="card space-y-3">
          <h2 id="suggested-title" className="text-lg font-medium">{t('Suggestions')}</h2>
          <label className="flex min-h-11 cursor-pointer items-center gap-3 text-sm">
            <input type="checkbox" className="size-5 accent-amber-400" checked={data.suggest}
              onChange={(e) => suggest(e.target.checked)} />
            {t('Suggest what only one person asked for, watched all of, and finished over 30 days ago')}
          </label>
          {data.suggest && data.suggested.length === 0 && <p className="text-sm text-zinc-400">{t('No suggestions now.')}</p>}
          {data.suggested.length > 0 && (
            <ul aria-label={t('Suggested')}>
              {data.suggested.map((e) => (
                <Entry key={`${e.kind}-${e.tmdb_id}-${e.tvdb_id}`} entry={e} busy={busy} onDecide={decide} />
              ))}
            </ul>
          )}
        </section>
      )}
      {data && data.done.length > 0 && (
        <section aria-labelledby="done-title" className="card space-y-2">
          <h2 id="done-title" className="text-lg font-medium">{t('Decided lately')}</h2>
          <ul className="space-y-1 text-sm">
            {data.done.map((d) => (
              <li key={d.id}>
                {doneLine(d)}
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
