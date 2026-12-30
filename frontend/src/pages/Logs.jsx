import { useCallback, useEffect, useState } from 'react';
import { api } from '../api.js';
import { t } from '../i18n.js';

const LEVELS = ['', 'INFO', 'WARNING', 'ERROR'];
const COLORS = { ERROR: 'text-red-400', CRITICAL: 'text-red-400', WARNING: 'text-amber-400', INFO: 'text-zinc-300', DEBUG: 'text-zinc-500' };

export default function Logs() {
  const [level, setLevel] = useState('');
  const [q, setQ] = useState('');
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);

  const load = useCallback(async () => {
    const params = new URLSearchParams();
    if (level) params.set('level', level);
    if (q.trim()) params.set('q', q.trim());
    try {
      setData(await api(`/system/logs${params.toString() ? `?${params}` : ''}`));
      setError(null);
    } catch (err) {
      setError(err.message);
    }
  }, [level, q]);

  useEffect(() => {
    load();
  }, [load]);

  return (
    <div className="card">
      <div className="mb-4 flex flex-wrap items-center gap-2">
        <h2 className="mr-auto text-lg font-medium">{t('Logs')}</h2>
        <select className="field w-auto" aria-label={t('Level')} value={level} onChange={(e) => setLevel(e.target.value)}>
          {LEVELS.map((l) => (
            <option key={l} value={l}>{l ? t('{level} and up', { level: l }) : t('Everything')}</option>
          ))}
        </select>
        <input className="field w-48" placeholder={t('Look for…')} aria-label={t('Look for')} value={q}
          onChange={(e) => setQ(e.target.value)} />
        <button className="btn-quiet" onClick={load}>{t('Refresh')}</button>
      </div>
      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      {data && data.entries.length === 0 && <p className="text-sm text-zinc-400">{t('Nothing logged yet.')}</p>}
      <ul className="space-y-1 font-mono text-xs">
        {data &&
          data.entries.map((e) => (
            <li key={e.id} className="break-words">
              <span className="text-zinc-500">{e.time.replace('T', ' ').slice(0, 19)}</span>{' '}
              <span className={COLORS[e.level] || ''}>{e.level}</span>{' '}
              <span className="text-zinc-500">{e.logger}</span> {e.message}
              {e.exception && <pre className="mt-1 whitespace-pre-wrap text-red-300">{e.exception}</pre>}
            </li>
          ))}
      </ul>
    </div>
  );
}
