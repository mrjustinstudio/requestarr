import { useState } from 'react';
import { api } from '../api.js';
import { startPlex, usePlexReturn } from '../plexSignIn.js';
import { N, labels, t } from '../i18n.js';

const ABOUT = labels({
  jellyfin: N('Use your Jellyfin user name and password. Requestarr passes them to Jellyfin and doesn’t keep them.'),
  emby: N('Use your Emby user name and password. Requestarr passes them to Emby and doesn’t keep them.'),
});

// Signing in: with a Requestarr password, or with Plex, Jellyfin or Emby
// when the server's admin turned those on (`media`, from /auth/status).
export default function Login({ onDone, media = [], problem = null }) {
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  // "requestarr", "jellyfin" or "emby": whose user name and password.
  const [using, setUsing] = useState('requestarr');
  const plex = usePlexReturn('signin', onDone);

  const servers = media.filter((m) => m.kind !== 'plex');
  const hasPlex = media.some((m) => m.kind === 'plex');
  const serverName = servers.find((m) => m.kind === using)?.name;

  const submit = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const path = using === 'requestarr' ? '/auth/login' : `/auth/media/${using}`;
      await api(path, { method: 'POST', body: { username, password } });
      onDone();
    } catch (err) {
      setError(err.message);
      setPassword('');
    } finally {
      setBusy(false);
    }
  };

  const withPlex = async () => {
    setBusy(true);
    setError(null);
    plex.setError(null);
    try {
      await startPlex('signin');
    } catch (err) {
      setError(err.message);
      setBusy(false);
    }
  };

  if (plex.waiting) {
    return (
      <div className="space-y-3" role="status">
        <p className="text-sm text-zinc-400">{t('Finishing your Plex sign-in…')}</p>
        <button type="button" className="btn-quiet" onClick={plex.cancel}>{t('Cancel')}</button>
      </div>
    );
  }

  // A Jellyfin or Emby account may have no password.
  const needsPassword = using === 'requestarr';

  return (
    <div className="space-y-4">
      {/* The reverse proxy signed someone in that has no profile here. */}
      {problem && <p role="alert" className="text-sm text-amber-300">{problem}</p>}
      {hasPlex && (
        <button type="button" className="btn w-full" onClick={withPlex} disabled={busy}>
          {t('Sign in with Plex')}
        </button>
      )}
      {plex.error && <p role="alert" className="text-sm text-red-400">{plex.error}</p>}
      {hasPlex && <p className="text-center text-xs text-zinc-500">{t('or')}</p>}
      {servers.length > 0 && (
        <div role="radiogroup" aria-label={t('Sign in with')} className="flex flex-wrap gap-1 rounded-lg border border-zinc-700 p-1">
          {[{ kind: 'requestarr', name: 'Requestarr' }, ...servers].map((m) => (
            <button key={m.kind} type="button" role="radio" aria-checked={using === m.kind}
              className={`flex-auto whitespace-nowrap rounded-md px-3 py-1.5 text-sm ${
                using === m.kind ? 'bg-zinc-700 text-zinc-100' : 'text-zinc-400 hover:text-zinc-100'
              }`}
              onClick={() => {
                setUsing(m.kind);
                setError(null);
              }}>
              {m.name}
            </button>
          ))}
        </div>
      )}
      <form onSubmit={submit} className="space-y-3">
        <input className="field" placeholder={serverName ? t('{name} user name', { name: serverName }) : t('User name')}
          aria-label={serverName ? t('{name} user name', { name: serverName }) : t('User name')} autoComplete="username"
          value={username} onChange={(e) => setUsername(e.target.value)} />
        <input className="field" type="password" placeholder={serverName ? t('{name} password', { name: serverName }) : t('Password')}
          aria-label={serverName ? t('{name} password', { name: serverName }) : t('Password')} autoComplete="current-password"
          value={password} onChange={(e) => setPassword(e.target.value)} />
        {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
        <button className="btn w-full" disabled={busy || !username || (needsPassword && !password)}>
          {serverName ? t('Sign in with {name}', { name: serverName }) : t('Sign in')}
        </button>
        <p className="text-xs text-zinc-500">
          {serverName ? ABOUT[using] : t('Forgot your password? Ask whoever runs this server to reset it.')}
        </p>
      </form>
    </div>
  );
}
