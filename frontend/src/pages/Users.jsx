import { useCallback, useEffect, useState } from 'react';
import { api } from '../api.js';
import { KINDS, KIND_LABEL, fromLimit, toLimit } from '../kinds.js';

function NewProfile({ onMade }) {
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [admin, setAdmin] = useState(false);
  const [autoApprove, setAutoApprove] = useState(false);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api('/users', {
        method: 'POST',
        body: { username, password, role: admin ? 'admin' : 'user', auto_approve: autoApprove },
      });
      setUsername('');
      setPassword('');
      setAdmin(false);
      setAutoApprove(false);
      onMade();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={submit} className="card max-w-3xl space-y-3">
      <h3 className="font-medium">New profile</h3>
      <div className="grid gap-3 sm:grid-cols-2">
        <input className="field" placeholder="User name" aria-label="New user name" value={username}
          onChange={(e) => setUsername(e.target.value)} />
        <input className="field" placeholder="First password (they change it)" aria-label="First password"
          value={password} onChange={(e) => setPassword(e.target.value)} />
      </div>
      <div className="flex flex-wrap gap-4 text-sm">
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={admin} onChange={(e) => setAdmin(e.target.checked)} /> Admin
        </label>
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={autoApprove} onChange={(e) => setAutoApprove(e.target.checked)} />
          Requests approved without asking
        </label>
      </div>
      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      <button className="btn" disabled={busy || !username || !password}>Make profile</button>
    </form>
  );
}

function LimitsEditor({ u, onSaved, onError }) {
  const [values, setValues] = useState(() => Object.fromEntries(KINDS.map((k) => [k, fromLimit(u.limits[k])])));
  const [busy, setBusy] = useState(false);

  const save = async () => {
    const limits = Object.fromEntries(KINDS.map((k) => [k, toLimit(values[k])]));
    if (Object.values(limits).some((v) => Number.isNaN(v))) {
      onError('Limits are whole numbers, or blank to follow the Settings page.');
      return;
    }
    setBusy(true);
    try {
      await api(`/users/${u.id}`, { method: 'PATCH', body: { limits } });
      onSaved();
    } catch (err) {
      onError(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mt-2 rounded-md border border-zinc-800 p-3 text-left text-sm">
      <p className="mb-2 text-xs text-zinc-500">
        Blank follows the Settings page. 0 means {u.username} can't request that kind. Admins have no limit.
      </p>
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        {KINDS.map((k) => (
          <label key={k} className="space-y-1">
            <span className="block text-xs text-zinc-400">{KIND_LABEL[k]}</span>
            <input className="field" inputMode="numeric" placeholder="Default" aria-label={`${KIND_LABEL[k]} limit for ${u.username}`}
              value={values[k]} onChange={(e) => setValues({ ...values, [k]: e.target.value })} />
          </label>
        ))}
      </div>
      <button className="btn mt-3" disabled={busy} onClick={save}>Save limits</button>
    </div>
  );
}

function ownLimits(u) {
  const parts = KINDS.filter((k) => u.limits[k] !== null).map((k) => `${KIND_LABEL[k].toLowerCase()} ${u.limits[k]}`);
  return parts.length ? ` · own limits: ${parts.join(', ')}` : '';
}

function Row({ u, me, onChange, onError }) {
  const [resetting, setResetting] = useState(false);
  const [editingLimits, setEditingLimits] = useState(false);
  const [temp, setTemp] = useState('');

  const patch = async (body) => {
    try {
      await api(`/users/${u.id}`, { method: 'PATCH', body });
      onChange();
    } catch (err) {
      onError(err.message);
    }
  };
  const reset = async () => {
    try {
      await api(`/users/${u.id}/password`, { method: 'POST', body: { password: temp } });
      setResetting(false);
      setTemp('');
      onChange();
    } catch (err) {
      onError(err.message);
    }
  };
  const remove = async () => {
    if (!window.confirm(`Remove ${u.username}'s profile?`)) return;
    try {
      await api(`/users/${u.id}`, { method: 'DELETE' });
      onChange();
    } catch (err) {
      onError(err.message);
    }
  };

  return (
    <tr className="border-t border-zinc-800 align-top">
      <td className="py-2 pr-3">
        <div className="font-medium">{u.username}</div>
        <div className="text-xs text-zinc-500">
          {u.is_admin ? 'Admin' : 'User'}
          {!u.is_active && ' · turned off'}
          {u.has_password === false
            ? ' · needs a first password'
            : u.must_change_password && ' · has to choose a password'}
          {!u.is_admin && ownLimits(u)}
        </div>
      </td>
      <td className="py-2 pr-3 text-sm">
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={u.auto_approve} onChange={(e) => patch({ auto_approve: e.target.checked })} />
          Auto-approve
        </label>
      </td>
      <td className="py-2 text-right">
        <div className="flex flex-wrap justify-end gap-2">
          <button className="btn-quiet" onClick={() => patch({ role: u.is_admin ? 'user' : 'admin' })}>
            {u.is_admin ? 'Make user' : 'Make admin'}
          </button>
          {u.id !== me.id && (
            <button className="btn-quiet" onClick={() => patch({ is_active: !u.is_active })}>
              {u.is_active ? 'Turn off' : 'Turn on'}
            </button>
          )}
          {!u.is_admin && (
            <button className="btn-quiet" onClick={() => setEditingLimits((v) => !v)}>Limits</button>
          )}
          <button className="btn-quiet" onClick={() => setResetting((v) => !v)}>
            {u.has_password === false ? 'Set first password' : 'Reset password'}
          </button>
          {u.id !== me.id && <button className="btn-quiet" onClick={remove}>Remove</button>}
        </div>
        {resetting && (
          <div className="mt-2 flex justify-end gap-2">
            <input className="field max-w-xs" placeholder="Temporary password" aria-label={`Temporary password for ${u.username}`}
              value={temp} onChange={(e) => setTemp(e.target.value)} />
            <button className="btn" disabled={!temp} onClick={reset}>Save</button>
          </div>
        )}
        {editingLimits && (
          <LimitsEditor
            u={u}
            onError={onError}
            onSaved={() => {
              setEditingLimits(false);
              onChange();
            }}
          />
        )}
      </td>
    </tr>
  );
}

export default function Users({ me }) {
  const [users, setUsers] = useState(null);
  const [error, setError] = useState(null);
  const [onlyWaiting, setOnlyWaiting] = useState(false);

  const load = useCallback(async () => {
    try {
      setUsers(await api('/users'));
      setError(null);
    } catch (err) {
      setError(err.message);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  // Profiles copied from Ombi wait for an admin to set a first password.
  const waiting = users ? users.filter((u) => u.has_password === false).length : 0;
  const shown = users && onlyWaiting && waiting > 0 ? users.filter((u) => u.has_password === false) : users;

  return (
    <div className="space-y-6">
      <NewProfile onMade={load} />
      <div className="card overflow-x-auto">
        <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
          <h3 className="font-medium">Profiles</h3>
          {waiting > 0 && (
            <label className="flex items-center gap-2 text-sm text-amber-300">
              <input type="checkbox" checked={onlyWaiting} onChange={(e) => setOnlyWaiting(e.target.checked)} />
              {waiting === 1 ? '1 needs a first password' : `${waiting} need a first password`}: show only these
            </label>
          )}
        </div>
        {error && <p role="alert" className="mb-2 text-sm text-red-400">{error}</p>}
        {!users ? (
          <p className="text-sm text-zinc-400">Loading…</p>
        ) : (
          <div className="overflow-x-auto">
          <table className="w-full">
            <tbody>
              {shown.map((u) => (
                <Row key={u.id} u={u} me={me} onChange={load} onError={setError} />
              ))}
            </tbody>
          </table>
          </div>
        )}
      </div>
    </div>
  );
}
