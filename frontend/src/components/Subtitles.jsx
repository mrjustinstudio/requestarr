import { useEffect, useId, useState } from 'react';
import Captions from 'lucide-react/icons/captions';
import { api } from '../api.js';
import { t, tp } from '../i18n.js';
import { PROBLEMS, haveWords, langName, subtitlesNotice, useSubtitlesOn } from '../subtitles.js';

// Subtitles through Bazarr: which languages a movie or an episode on the
// server has and lacks, and asking for one (missing, wrong or out of
// sync). Shown only when Bazarr is connected and the role can ask for
// subtitles; each part asks the server on its own, after the page, and
// shows nothing when Bazarr has nothing to say.

// The form: a language, then what's wrong with it. Languages there can be
// wrong or out of sync (not ones only inside the video); others missing.
export function AskSubtitles({ have, missing, onSend, onCancel, busy, label }) {
  const [languages, setLanguages] = useState(null);
  const [code, setCode] = useState(missing[0]?.code || have[0]?.code || '');
  const [problem, setProblem] = useState(null);
  const group = useId();
  useEffect(() => {
    let live = true;
    api('/subtitles/languages').then((got) => live && setLanguages(got)).catch(() => live && setLanguages([]));
    return () => {
      live = false;
    };
  }, []);
  // Bazarr's languages, the ones there or missing first.
  const known = new Map();
  for (const s of [...have, ...missing]) known.set(s.code, s);
  for (const l of languages || []) if (!known.has(l.code)) known.set(l.code, l);
  const list = [...known.values()];
  // A title with none listed starts on the first of Bazarr's languages.
  const chosen = code || list[0]?.code || '';
  const there = have.find((s) => s.code === chosen);
  const choices = there ? (there.file ? ['wrong', 'sync'] : ['wrong']) : ['missing'];
  const picked = choices.includes(problem) ? problem : choices[0];
  return (
    <form className="space-y-3 rounded-md border border-zinc-800 p-3" aria-label={label}
      onSubmit={(e) => { e.preventDefault(); if (chosen) onSend({ language: chosen, problem: picked }); }}>
      <label className="block text-sm text-zinc-400">
        {t('Language')}
        <select className="field mt-1" value={chosen} onChange={(e) => { setCode(e.target.value); setProblem(null); }}>
          {list.map((l) => <option key={l.code} value={l.code}>{langName(l)}</option>)}
        </select>
      </label>
      <fieldset className="space-y-1">
        <legend className="text-sm text-zinc-400">{t("What's wrong")}</legend>
        {choices.map((p) => (
          <label key={p} className="flex items-center gap-2 text-sm">
            <input type="radio" name={group} value={p} checked={picked === p} onChange={() => setProblem(p)} />
            {PROBLEMS[p]}
          </label>
        ))}
      </fieldset>
      {there && !there.file && (
        <p className="text-xs text-zinc-500">{t("These are inside the video, so they can't be synced. Wrong asks Bazarr for a separate file.")}</p>
      )}
      <div className="flex flex-wrap gap-2">
        <button type="submit" className="btn h-10" disabled={busy || !chosen}>{t('Ask for subtitles')}</button>
        <button type="button" className="btn-quiet h-10" onClick={onCancel}>{t('Cancel')}</button>
      </div>
    </form>
  );
}

// One line: "Subtitles: English, German · Missing: French". ``none``: say so
// when there are none at all (a title page; My requests shows nothing).
export function SubtitlesLine({ info, className = '', none = false }) {
  if (!info || (!none && !info.have?.length && !info.missing?.length)) return null;
  return (
    <p className={`flex flex-wrap items-center gap-x-2 text-xs text-zinc-400 ${className}`}>
      <Captions aria-hidden="true" className="size-3.5 shrink-0" />
      {!info.have?.length && !info.missing?.length && <span>{t('No subtitles yet')}</span>}
      {info.have.length > 0 && <span>{t('Subtitles: {languages}', { languages: haveWords(info.have) })}</span>}
      {info.missing.length > 0 && <span className="text-amber-300">{t('Missing: {languages}', { languages: info.missing.map(langName).join(', ') })}</span>}
    </p>
  );
}

// For My requests: a show's counts ("English (3 of 10 episodes)").
export function SubtitlesSummary({ info, className = '' }) {
  if (!info || (!info.have?.length && !info.missing?.length)) return null;
  if (info.episodes === undefined) return <SubtitlesLine info={info} className={className} />;
  const have = info.have.map((s) => t('{language} ({n} of {total} episodes)', { language: langName(s), n: s.episodes, total: info.episodes }));
  const missing = info.missing.map((s) => `${langName(s)} (${tp(s.episodes, '{n} episode', '{n} episodes')})`);
  return (
    <p className={`flex flex-wrap items-center gap-x-2 text-xs text-zinc-400 ${className}`}>
      <Captions aria-hidden="true" className="size-3.5 shrink-0" />
      {have.length > 0 && <span>{t('Subtitles: {languages}', { languages: have.join(', ') })}</span>}
      {missing.length > 0 && <span className="text-amber-300">{t('Missing: {languages}', { languages: missing.join(', ') })}</span>}
    </p>
  );
}

// The movie page's Subtitles part.
export function MovieSubtitles({ tmdbId, title }) {
  const on = useSubtitlesOn();
  const [info, setInfo] = useState(null);
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  useEffect(() => {
    if (!on) return undefined;
    let live = true;
    api(`/subtitles/movie/${tmdbId}`).then((got) => live && setInfo(got)).catch(() => live && setInfo(null));
    return () => {
      live = false;
    };
  }, [on, tmdbId]);
  if (!on || !info?.on_server) return null;
  const send = async ({ language, problem }) => {
    setBusy(true);
    setError(null);
    try {
      const req = await api('/requests', {
        method: 'POST',
        body: { kind: 'subtitles', tmdb_id: tmdbId, subtitles: { media: 'movie', language, problem } },
      });
      setAsking(false);
      setNotice(subtitlesNotice(req));
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <section aria-labelledby="subtitles-title" className="space-y-2">
      <h2 id="subtitles-title" className="text-lg font-semibold">{t('Subtitles')}</h2>
      <SubtitlesLine info={info} className="text-sm" none />
      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      {notice && <p role="status" className="text-sm text-emerald-400">{notice}</p>}
      {asking ? (
        <AskSubtitles have={info.have} missing={info.missing} busy={busy} onSend={send} onCancel={() => setAsking(false)}
          label={t('Ask for subtitles for {title}', { title })} />
      ) : (
        <button type="button" className="btn-quiet h-10" onClick={() => { setAsking(true); setNotice(null); }}>
          {t('Ask about subtitles')}
        </button>
      )}
    </section>
  );
}
