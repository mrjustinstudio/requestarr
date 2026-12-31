import { useCallback, useEffect, useState } from 'react';
import { api } from '../api.js';
import { KINDS, KIND_LABEL, fromLimit, kindsShown, toLimit } from '../kinds.js';
import { useReadyKinds } from '../setUp.js';
import { N, labels, t, tp } from '../i18n.js';
import { useConfirm } from '../confirm.js';
import { LoadingLines } from '../components/PageStates.jsx';

// A profile is an admin or has one of the roles on Settings, Roles.
const ADMIN = 'admin';
const KIND_WORD = labels({ movie: N('movies'), tv: N('TV'), book: N('books'), game: N('games'), comic: N('comics'), music: N('music'), manga: N('manga'), magazine: N('magazines'), podcast: N('podcasts'), youtube: N('YouTube channels'), subtitles: N('subtitles') });

function roleValue(u) {
  return u.is_admin ? ADMIN : String(u.role_id ?? '');
}

function roleBody(value) {
  return value === ADMIN ? { role: ADMIN } : { role_id: Number(value) };
}

function aboutRole(role) {
  if (!role) return t('Can do everything.');
  const parts = [];
  parts.push(
    role.kinds.length
      ? t('Asks for {kinds}.', { kinds: role.kinds.map((k) => KIND_WORD[k]).join(', ') })
      : t('Asks for nothing.'),
  );
  if (role.approve) parts.push(t("Approves everyone's requests, and their own approve themselves."));
  else if (role.auto_kinds.length) {
    parts.push(t('Approved without asking: {kinds}.', { kinds: role.auto_kinds.map((k) => KIND_WORD[k]).join(', ') }));
  } else parts.push(t('Their requests wait for approval.'));
  return `${parts.join(' ')} ${t('Change what it can do on Settings, Roles.')}`;
}

// Admins give any role. Someone who manages profiles gives only the roles
// that can't do more than theirs (givable), and never Admin.
function RoleSelect({ value, roles, onChange, label, describedBy, canAdmin = true }) {
  const offered = roles.filter((r) => r.givable !== false || String(r.id) === value);
  return (
    <select className="field w-auto py-1 text-sm" aria-label={label} aria-describedby={describedBy} value={value}
      onChange={(e) => onChange(e.target.value)}>
      {offered.map((r) => (
        <option key={r.id} value={String(r.id)} disabled={r.givable === false}>{r.name}</option>
      ))}
      {canAdmin && <option value={ADMIN}>{t('Admin')}</option>}
    </select>
  );
}

// Which kinds approve themselves for this profile.
function AutoKinds({ value, onChange, name, disabled = false }) {
  const shown = kindsShown(useReadyKinds());
  return (
    <fieldset className="flex flex-wrap gap-x-4 gap-y-1 text-sm" disabled={disabled}>
      <legend className="mb-1 text-xs text-zinc-400">
        {name
          ? t('Approved without asking {forName}', { forName: <span className="sr-only">{t('for {name}', { name })}</span> })
          : t('Approved without asking')}
      </legend>
      {shown.map((k) => (
        <label key={k} className="flex items-center gap-2">
          <input type="checkbox" checked={value.includes(k)}
            onChange={(e) => onChange(e.target.checked ? KINDS.filter((x) => x === k || value.includes(x)) : value.filter((x) => x !== k))} />
          {KIND_LABEL[k]}
        </label>
      ))}
    </fieldset>
  );
}

function NewProfile({ roles, canAdmin, onMade }) {
  const starting = String(roles.find((r) => r.key === 'user')?.id ?? roles[0]?.id ?? '');
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [picked, setRole] = useState(null);
  const role = picked ?? starting;
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api('/users', { method: 'POST', body: { username, password, ...roleBody(role) } });
      setUsername('');
      setPassword('');
      setRole(null);
      onMade();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={submit} className="card max-w-3xl space-y-3">
      <h3 className="font-medium">{t('New user')}</h3>
      <div className="grid gap-3 sm:grid-cols-2">
        <input className="field" placeholder={t('User name')} aria-label={t('New user name')} value={username}
          onChange={(e) => setUsername(e.target.value)} />
        <input className="field" placeholder={t('First password (they change it)')} aria-label={t('First password')}
          value={password} onChange={(e) => setPassword(e.target.value)} />
      </div>
      <div className="text-sm">
        <label className="block">
          {t('Role')}
          <span className="mt-1 block">
            <RoleSelect value={role} roles={roles} onChange={setRole} label={t('Role')} describedBy="new-role-about"
              canAdmin={canAdmin} />
          </span>
        </label>
        <p id="new-role-about" className="mt-1 text-xs text-zinc-400">
          {aboutRole(role === ADMIN ? null : roles.find((r) => String(r.id) === role))}
        </p>
      </div>
      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      <button className="btn" disabled={busy || !username || !password}>{t('Add user')}</button>
    </form>
  );
}

function LimitsEditor({ u, onSaved, onError }) {
  const [values, setValues] = useState(() => Object.fromEntries(KINDS.map((k) => [k, fromLimit(u.limits[k])])));
  const [busy, setBusy] = useState(false);
  const shown = kindsShown(useReadyKinds());

  const save = async () => {
    const limits = Object.fromEntries(KINDS.map((k) => [k, toLimit(values[k])]));
    if (Object.values(limits).some((v) => Number.isNaN(v))) {
      onError(t('Limits are whole numbers, or blank to follow the Settings page.'));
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
        {u.role_name
          ? t("Blank follows {role}, then the Requests settings. 0 means {name} can't request that kind. Admins have no limit.", { role: u.role_name, name: u.username })
          : t("Blank follows the role, then the Requests settings. 0 means {name} can't request that kind. Admins have no limit.", { name: u.username })}
      </p>
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        {shown.map((k) => (
          <label key={k} className="space-y-1">
            <span className="block text-xs text-zinc-400">{KIND_LABEL[k]}</span>
            <input className="field" inputMode="numeric" aria-label={t('{kind} limit for {name}', { kind: KIND_LABEL[k], name: u.username })}
              placeholder={u.role_limits?.[k] != null ? t('Role: {limit}', { limit: u.role_limits[k] }) : t('Default')}
              value={values[k]} onChange={(e) => setValues({ ...values, [k]: e.target.value })} />
          </label>
        ))}
      </div>
      <button className="btn mt-3" disabled={busy} onClick={save}>{t('Save limits')}</button>
    </div>
  );
}

function ownLimits(u, shown) {
  const parts = shown.filter((k) => u.limits[k] !== null).map((k) => `${KIND_LABEL[k].toLowerCase()} ${u.limits[k]}`);
  return parts.length ? ` · ${t('own limits: {limits}', { limits: parts.join(', ') })}` : '';
}

// Copied from Ombi and not set up yet: no password, and no Plex, Jellyfin
// or Emby account to sign in with.
const needsPassword = (u) => u.has_password === false && !(u.media || []).length;

function Row({ u, me, roles, onChange, onError }) {
  const shownKinds = kindsShown(useReadyKinds());
  const ask = useConfirm();
  // Someone who manages profiles but isn't an admin only looks at admins'
  // profiles and their own.
  const locked = !me.is_admin && (u.is_admin || u.id === me.id);
  const [resetting, setResetting] = useState(false);
  const [editingLimits, setEditingLimits] = useState(false);
  const [temp, setTemp] = useState('');
  const [resetBusy, setResetBusy] = useState(false);

  const patch = async (body) => {
    try {
      await api(`/users/${u.id}`, { method: 'PATCH', body });
      onChange();
    } catch (err) {
      onError(err.message);
    }
  };
  const reset = async () => {
    setResetBusy(true);
    try {
      await api(`/users/${u.id}/password`, { method: 'POST', body: { password: temp } });
      setResetting(false);
      setTemp('');
      onChange();
    } catch (err) {
      onError(err.message);
    } finally {
      setResetBusy(false);
    }
  };
  const unlink = async (l) => {
    const sure = await ask({
      title: t("Unlink {user}'s {service} account?", { user: u.username, service: l.service }),
      body: u.has_password === false && (u.media || []).length === 1
        ? t("{name} on {service} is no longer matched to this user, and they can't sign in until you give them a password.", { name: l.name, service: l.service })
        : t('{name} on {service} is no longer matched to this user.', { name: l.name, service: l.service }),
      confirm: t('Unlink'),
    });
    if (!sure) return;
    try {
      await api(`/users/${u.id}/media/${l.kind}`, { method: 'DELETE' });
      onChange();
    } catch (err) {
      onError(err.message);
    }
  };
  const remove = async () => {
    const sure = await ask({
      title: t('Delete {name}?', { name: u.username }),
      body: (u.media || []).length
        ? t('Their requests stay, without their name, and the rest is deleted for good, but signing in with {service} again can make them a new user (Turn off keeps them out).', { service: u.media[0].service })
        : t('Their requests stay, without their name, and the rest is deleted for good.'),
      confirm: t('Delete user'),
    });
    if (!sure) return;
    try {
      await api(`/users/${u.id}`, { method: 'DELETE' });
      onChange();
    } catch (err) {
      onError(err.message);
    }
  };

  return (
    <li className="space-y-2 border-t border-zinc-800 py-3" aria-label={u.username}>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="font-medium">{u.username}</div>
          <div className="text-xs text-zinc-500">
            {u.role_name || u.role}
            {!u.is_active && ` · ${t('turned off')}`}
            {needsPassword(u)
              ? ` · ${t('needs a first password')}`
              : u.must_change_password && ` · ${t('has to choose a password')}`}
            {!u.is_admin && ownLimits(u, shownKinds)}
          </div>
        </div>
        {!locked && <div className="flex flex-wrap justify-end gap-2">
          <RoleSelect value={roleValue(u)} roles={roles} label={t('Role for {name}', { name: u.username })}
            onChange={(v) => patch(roleBody(v))} canAdmin={me.is_admin} />
          {u.id !== me.id && (
            <button className="btn-quiet" onClick={() => patch({ is_active: !u.is_active })}>
              {u.is_active ? t('Turn off') : t('Turn on')}
            </button>
          )}
          {!u.is_admin && (
            <button className="btn-quiet" onClick={() => setEditingLimits((v) => !v)}>{t('Limits')}</button>
          )}
          <button className="btn-quiet" onClick={() => setResetting((v) => !v)}>
            {u.has_password === false ? t('Set first password') : t('Reset password')}
          </button>
          {u.id !== me.id && <button className="btn-quiet" onClick={remove}>{t('Delete')}</button>}
        </div>}
      </div>
      {(u.media || []).map((l) => (
        <p key={l.kind} className="flex flex-wrap items-center gap-2 text-xs text-zinc-400">
          {t('Signs in with {service} as {name}', { service: l.service, name: l.name })}
          {!locked && (
            <button type="button" className="text-amber-400 hover:underline"
              aria-label={t("Unlink {user}'s {service} account", { user: u.username, service: l.service })} onClick={() => unlink(l)}>
              {t('Unlink')}
            </button>
          )}
        </p>
      ))}
      {locked ? null : u.can_manage
        ? <p className="text-xs text-zinc-400">{t('Their own requests approve themselves.')}</p>
        : (
          <div className="space-y-1">
            <label className="flex items-center gap-2 text-xs text-zinc-400">
              <input type="checkbox" checked={!u.auto_approve_own} aria-label={t('Approve as {role} does, for {name}', { role: u.role_name, name: u.username })}
                onChange={(e) => patch({ auto_approve_kinds: e.target.checked ? null : (u.auto_approve_kinds || []) })} />
              {u.role_name ? t('Approve as {role} does', { role: u.role_name }) : t('Approve as the role does')}
              {!u.auto_approve_own && `: ${(u.auto_approve_kinds || []).length ? (u.auto_approve_kinds || []).map((k) => KIND_WORD[k]).join(', ') : t('nothing without asking')}`}
            </label>
            {u.auto_approve_own && (
              <AutoKinds value={u.auto_approve_kinds || []} name={u.username}
                onChange={(kinds) => patch({ auto_approve_kinds: kinds })} />
            )}
          </div>
        )}
      {resetting && (
          <div className="flex flex-wrap justify-end gap-2">
            <input className="field max-w-xs" placeholder={t('Temporary password')} aria-label={t('Temporary password for {name}', { name: u.username })}
              value={temp} onChange={(e) => setTemp(e.target.value)} />
            <button className="btn" disabled={resetBusy || !temp} onClick={reset}>{t('Save')}</button>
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
    </li>
  );
}

export default function Users({ me }) {
  const [users, setUsers] = useState(null);
  const [roles, setRoles] = useState([]);
  const [error, setError] = useState(null);
  const [onlyWaiting, setOnlyWaiting] = useState(false);

  const load = useCallback(async () => {
    try {
      const [people, made] = await Promise.all([api('/users'), api('/roles')]);
      setUsers(people);
      setRoles(made.roles);
      setError(null);
    } catch (err) {
      setError(err.message);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  // Profiles copied from Ombi wait for an admin to set a first password.
  const waiting = users ? users.filter(needsPassword).length : 0;
  const shown = users && onlyWaiting && waiting > 0 ? users.filter(needsPassword) : users;

  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-semibold leading-tight">{t('Users')}</h1>
      {roles.length > 0 && <NewProfile roles={roles} canAdmin={me.is_admin} onMade={load} />}
      <div className="card">
        <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
          <h3 className="font-medium">{t('Users')}</h3>
          {waiting > 0 && (
            <label className="flex items-center gap-2 text-sm text-amber-300">
              <input type="checkbox" checked={onlyWaiting} onChange={(e) => setOnlyWaiting(e.target.checked)} />
              {tp(waiting, '{n} needs a first password: show only these', '{n} need a first password: show only these')}
            </label>
          )}
        </div>
        {error && <p role="alert" className="mb-2 text-sm text-red-400">{error}</p>}
        {!users ? (
          !error && <LoadingLines count={4} />
        ) : (
          <ul aria-label={t('Users')}>
            {shown.map((u) => (
              <Row key={u.id} u={u} me={me} roles={roles} onChange={load} onError={setError} />
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
