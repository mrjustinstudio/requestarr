import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '../api.js';
import { withBase } from '../base.js';
import { useConfirm } from '../confirm.js';
import { asDate, dateTimeText } from '../dates.js';
import { t } from '../i18n.js';
import { fileSize } from '../sizes.js';
import { useToast } from '../toasts.js';

const LEVELS = ['', 'INFO', 'WARNING', 'ERROR'];
const COLORS = { ERROR: 'text-red-400', CRITICAL: 'text-red-400', WARNING: 'text-amber-400', INFO: 'text-zinc-300', DEBUG: 'text-zinc-500' };

// A log line's time in this computer's own time zone, to the second:
// "2026-12-29 10:00:05". The server writes them in UTC.
function lineTime(iso) {
  const at = asDate(iso);
  if (Number.isNaN(at.getTime())) return String(iso ?? '');
  const two = (n) => String(n).padStart(2, '0');
  return `${at.getFullYear()}-${two(at.getMonth() + 1)}-${two(at.getDate())} ${two(at.getHours())}:${two(at.getMinutes())}:${two(at.getSeconds())}`;
}

// System, Logs, as in Radarr and Sonarr: the newest lines on screen (older
// ones on request), Clear for that list, and the log files to download.
// Clear empties the server's whole on-screen list (every level, whatever
// the filter shows); the files are kept.
export default function Logs() {
  const ask = useConfirm();
  const toast = useToast();
  const [level, setLevel] = useState('');
  const [q, setQ] = useState('');
  const [data, setData] = useState(null);
  const [files, setFiles] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  // Each new list (a filter, a search, Refresh, Clear) is a new turn: a
  // reply from an older turn, Show older's included, is dropped.
  const turn = useRef(0);
  // Where focus goes when the button that had it goes away.
  const heading = useRef(null);
  const filesRead = useRef(false);

  const query = useCallback(
    (before) => {
      const params = new URLSearchParams();
      if (level) params.set('level', level);
      if (q.trim()) params.set('q', q.trim());
      if (before) params.set('before_id', String(before));
      return api(`/system/logs${params.toString() ? `?${params}` : ''}`);
    },
    [level, q],
  );

  const load = useCallback(async () => {
    turn.current += 1;
    const mine = turn.current;
    try {
      const got = await query();
      if (mine !== turn.current) return;
      setData(got);
      setError(null);
    } catch (err) {
      if (mine === turn.current) setError(err.message);
    }
  }, [query]);

  // The files don't change with the filter: read once, and on Refresh.
  const loadFiles = useCallback(async () => {
    try {
      setFiles(await api('/system/logs/files'));
    } catch (err) {
      setFiles({ error: err.message });
    }
  }, []);

  useEffect(() => {
    load();
    if (!filesRead.current) {
      filesRead.current = true;
      loadFiles();
    }
  }, [load, loadFiles]);

  const refresh = () => {
    load();
    loadFiles();
  };

  const older = async () => {
    const mine = turn.current;
    const shown = data;
    const last = shown.entries[shown.entries.length - 1];
    setBusy(true);
    try {
      const more = await query(last.id);
      if (mine !== turn.current) return;
      setData({ ...more, entries: [...shown.entries, ...more.entries] });
      if (!more.has_more) heading.current?.focus();
    } catch (err) {
      if (mine === turn.current) toast.failed(err.message);
    } finally {
      setBusy(false);
    }
  };

  const clear = async () => {
    const sure = await ask({
      title: t('Clear the log list?'),
      body: t('This empties the whole list, every level, not only what is shown. The log files are kept.'),
      confirm: t('Clear'),
    });
    if (!sure) return;
    setBusy(true);
    try {
      await api('/system/logs', { method: 'DELETE' });
      toast.done(t('Cleared.'));
      await load();
      heading.current?.focus();
    } catch (err) {
      toast.failed(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex flex-col gap-4">
      <div className="card">
        <div className="mb-4 flex flex-wrap items-center gap-2">
          <h2 ref={heading} tabIndex={-1} className="mr-auto text-lg font-medium focus:outline-none">{t('Logs')}</h2>
          <select className="field w-auto" aria-label={t('Level')} value={level} onChange={(e) => setLevel(e.target.value)}>
            {LEVELS.map((l) => (
              <option key={l} value={l}>{l ? t('{level} and up', { level: l }) : t('Everything')}</option>
            ))}
          </select>
          <input className="field w-48" placeholder={t('Look for…')} aria-label={t('Look for')} value={q}
            onChange={(e) => setQ(e.target.value)} />
          <button type="button" className="btn-quiet" onClick={refresh}>{t('Refresh')}</button>
          <button type="button" className="btn-quiet" disabled={busy} onClick={clear}>
            {t('Clear')}
          </button>
        </div>
        {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
        {data && data.entries.length === 0 && <p className="text-sm text-zinc-400">{t('Nothing logged yet.')}</p>}
        <ul className="space-y-1 font-mono text-xs">
          {data &&
            data.entries.map((e) => (
              <li key={e.id} className="break-words">
                <span className="text-zinc-500">{lineTime(e.time)}</span>{' '}
                <span className={COLORS[e.level] || ''}>{e.level}</span>{' '}
                <span className="text-zinc-500">{e.logger}</span> {e.message}
                {e.exception && <pre className="mt-1 whitespace-pre-wrap text-red-300">{e.exception}</pre>}
              </li>
            ))}
        </ul>
        {data?.has_more && (
          <button type="button" className="btn-quiet mt-3" disabled={busy} onClick={older}>{t('Show older')}</button>
        )}
      </div>
      {files && (
        <div className="card">
          <h2 className="mb-3 text-lg font-medium">{t('Log files')}</h2>
          {files.error ? (
            <p role="alert" className="text-sm text-red-400">{files.error}</p>
          ) : !files.folder ? (
            <p className="text-sm text-zinc-400">{t("Log files are off: Requestarr can't write in its data folder.")}</p>
          ) : files.files.length === 0 ? (
            <p className="text-sm text-zinc-400">{t('No log files yet.')}</p>
          ) : (
            <ul aria-label={t('Log files')} className="divide-y divide-zinc-800 border-y border-zinc-800 text-sm">
              {files.files.map((f) => (
                <li key={f.name} className="flex flex-wrap items-center gap-x-4 gap-y-2 py-2">
                  <div className="mr-auto min-w-0">
                    <p className="font-mono">{f.name}</p>
                    <p className="text-xs text-zinc-400">
                      <span>{dateTimeText(f.modified)}</span> · <span>{fileSize(f.size)}</span>
                    </p>
                  </div>
                  <a className="btn-quiet" href={withBase(`/api/system/logs/files/${encodeURIComponent(f.name)}`)}
                    download={f.name} aria-label={t('Download {file}', { file: f.name })}>{t('Download')}</a>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}
