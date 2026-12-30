import { useState } from 'react';
import { api } from '../api.js';
import { t } from '../i18n.js';

// hasPassword false: a profile that signs in with Plex, Jellyfin or Emby
// chooses its first Requestarr password, with no current one to type.
export default function ChangePassword({ onDone, hasPassword = true }) {
  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const [again, setAgain] = useState('');
  const [error, setError] = useState(null);
  const [done, setDone] = useState(false);
  const [busy, setBusy] = useState(false);

  const submit = async (e) => {
    e.preventDefault();
    setDone(false);
    if (next !== again) {
      setError(t("The two new passwords don't match."));
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await api('/auth/password', {
        method: 'POST',
        body: { current_password: current, new_password: next },
      });
      setCurrent('');
      setNext('');
      setAgain('');
      setDone(true);
      onDone();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={submit} className="space-y-3">
      {hasPassword && (
        <input className="field" type="password" placeholder={t('Current password')} aria-label={t('Current password')}
          autoComplete="current-password" value={current} onChange={(e) => setCurrent(e.target.value)} />
      )}
      <input className="field" type="password" placeholder={t('New password (8 or more characters)')} aria-label={t('New password')}
        autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} />
      <input className="field" type="password" placeholder={t('New password again')} aria-label={t('New password again')}
        autoComplete="new-password" value={again} onChange={(e) => setAgain(e.target.value)} />
      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      {done && <p className="text-sm text-emerald-400">{t('Password changed. Your other devices are signed out.')}</p>}
      <button className="btn w-full" disabled={busy || (hasPassword && !current) || !next}>
        {hasPassword ? t('Change password') : t('Choose password')}
      </button>
    </form>
  );
}
