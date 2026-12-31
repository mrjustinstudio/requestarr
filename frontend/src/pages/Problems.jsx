import { useCallback, useEffect, useState } from 'react';
import { api } from '../api.js';
import { GreyRows, Spinner } from '../components/Searching.jsx';
import { filesWords, releaseLine } from '../problems.js';
import { N, labels, t } from '../i18n.js';
import { dateTimeText } from '../dates.js';
import When from '../components/When.jsx';
import { LoadingLines } from '../components/PageStates.jsx';

const KIND_WORD = labels({ movie: N('Movie'), tv: N('TV show'), book: N('Book'), game: N('Game'), comic: N('Comic'), music: N('Album'), manga: N('Manga'), magazine: N('Magazine'), podcast: N('Podcast') });
const APP_WORD = { movie: 'Radarr', tv: 'Sonarr', music: 'Lidarr' };
const STATUS_WORD = labels({ open: N('Open'), working: N('In progress'), resolved: N('Fixed'), wontfix: N("Can't fix") });
const ACTIVE = ['open', 'working'];

function statusWord(p) {
  if (p.fix && ACTIVE.includes(p.status)) return t('Being fixed');
  return STATUS_WORD[p.status] || p.status;
}

function whenOf(at) {
  return dateTimeText(at);
}

// Reported, then each change, oldest first.
function History({ p }) {
  const rows = p.history || [];
  if (rows.length < 2) return null;
  return (
    <details className="mt-1 text-xs text-zinc-400">
      <summary className="cursor-pointer">{t('History ({n})', { n: rows.length })}</summary>
      <ol className="mt-1 space-y-0.5" aria-label={t('History of {title}', { title: p.title })}>
        {rows.map((h, i) => (
          <li key={i}>
            {whenOf(h.at)} · {h.label}
            {h.by ? ` · ${h.by}` : ''}
            {h.note ? `: ${h.note}` : ''}
          </li>
        ))}
      </ol>
    </details>
  );
}

// In progress (or an update), Mark fixed, or Can't fix with the reason.
function StatusForm({ p, onChanged }) {
  const [text, setText] = useState('');
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  const move = async (status) => {
    setBusy(true);
    setError(null);
    try {
      onChanged(await api(`/problems/${p.id}/status`, { method: 'POST', body: { status, note: text.trim() || null } }));
      setText('');
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={(e) => { e.preventDefault(); move('resolved'); }} className="flex w-full flex-wrap gap-2">
      <input className="field min-w-0 flex-1 basis-52" maxLength={1000}
        placeholder={t("Note for them (Can't fix needs one)")} aria-label={t('Note about {title}', { title: p.title })}
        value={text} onChange={(e) => setText(e.target.value)} />
      <button type="button" className="btn-quiet h-10" disabled={busy} onClick={() => move('working')}>
        {p.status === 'working' ? t('Send update') : t('In progress')}
      </button>
      <button className="btn h-10" disabled={busy}>{t('Mark fixed')}</button>
      <button type="button" className="btn-quiet h-10" disabled={busy} onClick={() => move('wontfix')}>{t("Can't fix")}</button>
      {error && <p role="alert" className="w-full text-sm text-red-400">{error}</p>}
    </form>
  );
}

// What a fix deletes, in words, for the "are you sure" line.
function deleteWords(files) {
  if (!files) return '';
  if (files.missing_only) return '';
  if (!files.files.length) return ` ${t('Nothing is on the server to delete.')}`;
  return ` ${t("This deletes {files} from the server and blocks the old copy so it isn't picked again.", { files: filesWords(files.files) })}`;
}

function Confirm({ text, yes, busy, ready = true, onYes, onNo, children }) {
  return (
    <div role="group" aria-label={t('Are you sure?')} className="w-full space-y-2 rounded-md border border-amber-500/40 bg-amber-500/5 p-3">
      {children}
      <p className="text-sm text-zinc-200">{text}</p>
      <div className="flex flex-wrap gap-2">
        <button type="button" className="btn h-10" disabled={busy || !ready} onClick={onYes}>{yes}</button>
        <button type="button" className="btn-quiet h-10" disabled={busy} onClick={onNo}>{t('Back')}</button>
      </div>
    </div>
  );
}

// Radarr's, Sonarr's or Lidarr's list of other copies; picking one downloads it.
function Releases({ p, files, onFixed }) {
  const [rows, setRows] = useState(null);
  const [error, setError] = useState(null);
  const [chosen, setChosen] = useState(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api(`/problems/${p.id}/releases`)
      .then(setRows)
      .catch((err) => setError(err.message));
  }, [p.id]);

  const replace = async () => {
    setBusy(true);
    setError(null);
    try {
      onFixed(await api(`/problems/${p.id}/replace`, {
        method: 'POST', body: { guid: chosen.guid, indexer_id: chosen.indexer_id },
      }));
    } catch (err) {
      setError(err.message);
      setChosen(null);
    } finally {
      setBusy(false);
    }
  };

  if (chosen) {
    return (
      <Confirm busy={busy} yes={t('Yes, replace it')} onYes={replace} onNo={() => setChosen(null)}
        text={`${t('Download {title}?', { title: chosen.title })}${deleteWords(files)}`} />
    );
  }
  return (
    <div className="w-full space-y-2">
      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      {!rows && !error && (
        <>
          <p role="status" className="flex items-center gap-2 text-sm text-zinc-400">
            <Spinner />{t("Asking {app}'s indexers. This can take a minute or two…", { app: APP_WORD[p.kind] })}
          </p>
          <GreyRows />
        </>
      )}
      {rows && rows.length === 0 && <p className="text-sm text-zinc-400">{t('The indexers have no other copies.')}</p>}
      {rows && rows.length > 0 && (
        <ul aria-label={t('Copies of {title}', { title: p.title })} className="max-h-[32rem] divide-y divide-zinc-800 overflow-y-auto rounded-md border border-zinc-800">
          {rows.map((r) => (
            <li key={r.guid} className="flex flex-wrap items-center gap-2 p-2">
              <div className="min-w-0 flex-[1_1_12rem]">
                <p className="break-words text-sm">{r.title}</p>
                <p className="text-xs text-zinc-400">{releaseLine(r)}{r.full_season ? ` · ${t('Whole season')}` : ''}{r.discography ? ` · ${t('Whole discography')}` : ''}</p>
                {r.rejected && r.rejections.length > 0 && (
                  <p className="text-xs text-amber-300">
                    {t('{app} would skip it: {reasons}', { app: APP_WORD[p.kind], reasons: r.rejections.join('; ') })}
                  </p>
                )}
              </div>
              <button type="button" className="btn-quiet h-10" aria-label={t('Use {title}', { title: r.title })} onClick={() => setChosen(r)}>
                {t('Use this')}
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

// Pick a replacement, Search again or Mark fixed.
function FixButtons({ p, onChanged }) {
  const [mode, setMode] = useState(null); // 'pick' | 'search'
  const [files, setFiles] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const [part, setPart] = useState(null);
  const can = p.can_fix || {};
  const choices = (files && files.choices) || [];
  const chosen = choices.find((c) => c.part === part);

  const open = async (next) => {
    setMode(next);
    setError(null);
    if (files) return;
    try {
      setFiles(await api(`/problems/${p.id}/files`));
    } catch (err) {
      setError(err.message);
      setMode(null);
    }
  };

  const search = async () => {
    setBusy(true);
    setError(null);
    try {
      onChanged(await api(`/problems/${p.id}/search`, part ? { method: 'POST', body: { part } } : { method: 'POST' }));
      setMode(null);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mt-2 flex w-full flex-wrap gap-2">
      {(can.replace || can.search) && !mode && (
        <>
          {can.replace && <button type="button" className="btn-quiet h-10" onClick={() => open('pick')}>{t('Pick a replacement')}</button>}
          {can.search && <button type="button" className="btn-quiet h-10" onClick={() => open('search')}>{t('Search again')}</button>}
        </>
      )}
      {mode === 'pick' && files && (
        <>
          <Releases p={p} files={files} onFixed={(x) => { setMode(null); onChanged(x); }} />
          <button type="button" className="btn-quiet h-10" onClick={() => setMode(null)}>{t('Close the list')}</button>
        </>
      )}
      {mode === 'search' && files && (
        <Confirm busy={busy} yes={files.missing_only ? t('Yes, search') : t('Yes, delete and search')} onYes={search}
          onNo={() => setMode(null)} ready={!choices.length || Boolean(chosen)}
          text={files.missing_only
            ? p.kind === 'music'
              ? t('Search for the missing tracks of {title}?', { title: p.title })
              : t('Search for the missing episodes of {title}?', { title: p.title })
            : choices.length && !chosen
              ? t('Pick which copy is bad.')
              : `${t('Search for a new copy of {title}?', { title: p.title })}${deleteWords(chosen ? { files: chosen.files } : files)}`}>
          {choices.length > 0 && (
            <fieldset>
              <legend className="mb-1 text-sm text-zinc-200">{t('Which copy?')}</legend>
              <div className="flex flex-col gap-1">
                {choices.map((c) => (
                  <label key={c.part} className="flex min-h-11 items-center gap-2 text-sm">
                    <input type="radio" name={`part-${p.id}`} value={c.part} checked={part === c.part}
                      onChange={() => setPart(c.part)} className="size-5" />
                    <span>{c.label}: {c.files.join(', ')}</span>
                  </label>
                ))}
              </div>
            </fieldset>
          )}
        </Confirm>
      )}
      {mode && !files && !error && <p className="text-sm text-zinc-400">{t('Looking up the files…')}</p>}
      {can.why && <p className="w-full text-xs text-zinc-500">{t("Can't replace it from here: {why}", { why: can.why })}</p>}
      {error && <p role="alert" className="w-full text-sm text-red-400">{error}</p>}
      {!mode && <StatusForm p={p} onChanged={onChanged} />}
    </div>
  );
}

// "open" lists In progress too, and "resolved" lists Can't fix too.
const SHOW = [
  ['open', N('Open')],
  ['resolved', N('Done')],
  ['', N('All')],
];

export default function Problems({ me }) {
  // Admins and roles that handle problem reports see and move on everyone's.
  const handles = me.is_admin || !!me.rights?.problems;
  const [show, setShow] = useState('open');
  const [rows, setRows] = useState(null);
  const [error, setError] = useState(null);

  const load = useCallback(async () => {
    try {
      setRows(await api(show ? `/problems?status=${show}` : '/problems'));
      setError(null);
    } catch (err) {
      setError(err.message);
    }
  }, [show]);

  useEffect(() => {
    load();
  }, [load]);

  const withdraw = async (p) => {
    try {
      await api(`/problems/${p.id}`, { method: 'DELETE' });
      load();
    } catch (err) {
      setError(err.message);
    }
  };

  const reopen = async (p) => {
    try {
      await api(`/problems/${p.id}/status`, { method: 'POST', body: { status: 'open' } });
      load();
    } catch (err) {
      setError(err.message);
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <h1 className="mr-auto text-2xl font-semibold leading-tight">{handles ? t('Problems') : t('My problem reports')}</h1>
        <div className="flex rounded-md border border-zinc-700 p-0.5 text-sm" role="group" aria-label={t('Which reports')}>
          {SHOW.map(([value, label]) => (
            <button key={label} type="button" aria-pressed={show === value}
              className={`rounded-sm px-3 py-1 ${show === value ? 'bg-zinc-700 text-amber-400' : 'text-zinc-300'}`}
              onClick={() => setShow(value)}>
              {t(label)}
            </button>
          ))}
        </div>
      </div>
      <div className="card">
        <p className="mb-2 text-sm text-zinc-400">
          {handles
            ? t("Reports from everyone. Moving one on (In progress, Fixed, Can't fix) tells the person who sent it.")
            : t('To report something, use "Report a problem" on its page, on My requests, or on a search result that is on the server.')}
        </p>
        {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
        {!rows && !error && <LoadingLines count={4} />}
        {rows && rows.length === 0 && <p className="text-sm text-zinc-400">{t('No reports here.')}</p>}
        <ul>
          {rows && rows.map((p) => (
            <li key={p.id} className="flex flex-wrap items-start gap-3 border-t border-zinc-800 py-3 first:border-t-0">
              <div className="min-w-0 flex-[1_1_16rem]">
                <div className="font-medium">
                  {p.author ? t('{title} by {author}', { title: p.title, author: p.author }) : p.title}
                  {p.year && ` (${p.year})`}
                  {p.platform_name && ` (${p.platform_name})`}
                </div>
                <div className="text-xs text-zinc-500">
                  {KIND_WORD[p.kind]} · {p.type_label}
                  {p.where && ` · ${p.where}`}
                  {handles && p.user && ` · ${p.user}`} · <When at={p.created_at} />
                  {` · ${statusWord(p)}`}
                </div>
                {p.note && <p className="mt-1 text-sm text-zinc-300">{p.note}</p>}
                {ACTIVE.includes(p.status) && p.fix && (
                  <p className="mt-1 text-sm text-sky-300">
                    {p.fix_detail ? `${p.fix_detail}. ` : ''}{t('It closes by itself when the new copy is on the server.')}
                  </p>
                )}
                {p.status === 'working' && !p.fix && p.answer && (
                  <p className="mt-1 text-sm text-sky-300">{t('In progress: {answer}', { answer: p.answer })}</p>
                )}
                {p.status === 'resolved' && (
                  <p className="mt-1 text-sm text-emerald-400">
                    {p.answer
                      ? `${p.resolved_by || t('Admin')}: ${p.answer}`
                      : p.resolved_by
                        ? t('Marked fixed by {name}.', { name: p.resolved_by })
                        : t('Marked fixed by an admin.')}
                  </p>
                )}
                {p.status === 'wontfix' && (
                  <p className="mt-1 text-sm text-amber-300">
                    {t("Can't fix. {name}: {answer}", { name: p.resolved_by || t('Admin'), answer: p.answer })}
                  </p>
                )}
                <History p={p} />
                {handles && ACTIVE.includes(p.status) && <FixButtons p={p} onChanged={load} />}
              </div>
              {p.status === 'open' && p.user_id === me.id && (
                <button className="btn-quiet h-10" onClick={() => withdraw(p)}>{t('Take back')}</button>
              )}
              {handles && !ACTIVE.includes(p.status) && (
                <button className="btn-quiet h-10" aria-label={t('Reopen {title}', { title: p.title })} onClick={() => reopen(p)}>{t('Reopen')}</button>
              )}
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}
