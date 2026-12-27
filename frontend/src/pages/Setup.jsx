import { useState } from 'react';
import { api } from '../api.js';

// From outside the home network (as far as Requestarr can tell), the first
// admin also needs the one-time setup code Requestarr writes to its log.
export default function Setup({ onDone, codeNeeded = false }) {
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [again, setAgain] = useState('');
  const [askCode, setAskCode] = useState(codeNeeded);
  const [code, setCode] = useState('');
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e) => {
    e.preventDefault();
    if (password !== again) {
      setError("The two passwords don't match.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const body = { username, password };
      if (askCode) body.setup_code = code;
      await api('/auth/setup', { method: 'POST', body });
      onDone();
    } catch (err) {
      if (err.status === 403) setAskCode(true);
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={submit} className="space-y-3">
      <p className="text-sm text-zinc-400">
        This first profile is the admin. You'll make everyone else's profile after this.
      </p>
      <input className="field" placeholder="User name" aria-label="User name" autoComplete="username"
        value={username} onChange={(e) => setUsername(e.target.value)} />
      <input className="field" type="password" placeholder="Password (8 or more characters)" aria-label="Password"
        autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} />
      <input className="field" type="password" placeholder="Same password again" aria-label="Same password again"
        autoComplete="new-password" value={again} onChange={(e) => setAgain(e.target.value)} />
      {askCode && (
        <div className="space-y-1">
          <input className="field font-mono uppercase" placeholder="Setup code" aria-label="Setup code"
            autoComplete="one-time-code" autoCapitalize="characters" spellCheck={false}
            value={code} onChange={(e) => setCode(e.target.value)} />
          <p className="text-xs text-zinc-500">
            Requestarr can't tell that you're on your home network, so it needs the setup code from its
            log. On the server, run <code>docker logs requestarr</code>, or open{' '}
            <code>logs/requestarr.log</code> in its data folder.
          </p>
        </div>
      )}
      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      <button className="btn w-full" disabled={busy || !username || !password || (askCode && !code.trim())}>
        Make admin profile
      </button>
    </form>
  );
}
