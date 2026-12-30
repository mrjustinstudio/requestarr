import { useEffect, useState } from 'react';
import { Link } from 'react-router';
import { api } from '../api.js';
import { t, tp } from '../i18n.js';
import When from '../components/When.jsx';
import { LoadingLines } from '../components/PageStates.jsx';
import { imageSrc } from '../pictures.js';

// Your Requestarr inbox. Opening it marks everything read. Clear all
// deletes your own alerts after asking.
export default function Alerts({ onRead }) {
  const [rows, setRows] = useState(null);
  const [error, setError] = useState(null);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const count = rows ? rows.length : 0;

  const clearAll = async () => {
    setBusy(true);
    setError(null);
    try {
      const out = await api('/alerts/clear', { method: 'POST' });
      setRows([]);
      onRead?.(out.unread);
      setConfirming(false);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    let live = true;
    api('/alerts')
      .then(async (r) => {
        if (!live) return;
        setRows(r.alerts);
        if (r.unread > 0) {
          const after = await api('/alerts/read', { method: 'POST', body: {} });
          if (live) onRead?.(after.unread);
        }
      })
      .catch((err) => live && setError(err.message));
    return () => {
      live = false;
    };
  }, [onRead]);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-baseline gap-2">
        <h1 className="mr-auto text-2xl font-semibold leading-tight">{t('Alerts')}</h1>
        <Link to="/account" className="text-sm text-amber-400 underline">{t('Email alerts')}</Link>
        {!confirming && (
          <button type="button" className="btn-quiet" disabled={count === 0 || busy} onClick={() => setConfirming(true)}>
            {t('Clear all')}
          </button>
        )}
      </div>
      <div className="card">
        {confirming && count > 0 && (
          <div className="mb-3 rounded-lg border border-zinc-700 p-3 text-sm">
            <p className="mb-2">
              {tp(count, "Clear your {n} alert? This can't be undone.", "Clear all {n} alerts? This can't be undone.")}
            </p>
            <div className="flex flex-wrap gap-2">
              <button type="button" className="btn" disabled={busy} onClick={clearAll}>{t('Clear')}</button>
              <button type="button" className="btn-quiet" disabled={busy} onClick={() => setConfirming(false)}>{t('Cancel')}</button>
            </div>
          </div>
        )}
        {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
        {!rows && !error && <LoadingLines count={4} />}
        {rows && rows.length === 0 && <p className="text-sm text-zinc-400">{t('No alerts.')}</p>}
        <ul>
          {rows && rows.map((a) => (
            <li key={a.id} className="flex items-start gap-3 border-t border-zinc-800 py-3 first:border-t-0">
              {a.poster ? (
                <img src={imageSrc(a.poster)} alt="" loading="lazy" className="aspect-[2/3] w-10 shrink-0 rounded-sm object-cover" />
              ) : (
                <div className="aspect-[2/3] w-10 shrink-0 rounded-sm bg-zinc-800" aria-hidden="true" />
              )}
              <div className="min-w-0 flex-1">
                <div className={`font-medium ${a.read ? '' : 'text-amber-300'}`}>
                  {a.link ? <Link to={a.link} className="hover:underline">{a.title}</Link> : a.title}
                </div>
                {a.body && <p className="text-sm text-zinc-400">{a.body}</p>}
                <div className="text-xs text-zinc-500">
                  <When at={a.created_at} />
                  {!a.read && ` · ${t('New')}`}
                </div>
              </div>
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}
