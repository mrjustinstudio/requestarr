import { useEffect, useState } from 'react';
import { api } from '../api.js';
import { t, tp } from '../i18n.js';
import { dateTimeText } from '../dates.js';
import { LoadingLines } from '../components/PageStates.jsx';

// Settings, Sign-in, under a media server: keep its people in step with
// the profiles, once a day (services/people_sync.py). New people get a
// profile with the role picked here (also at a first sign-in), people who
// lose access have theirs turned off and back on when access returns, Plex
// emails are copied, and people left out are never touched.

function lastWords(last) {
  if (!last) return null;
  const when = dateTimeText(last.at);
  if (last.error) return t('Last run {when}: {error}', { when, error: last.error });
  const parts = [
    tp(last.made, '{n} new user', '{n} new users'),
    tp(last.turned_off, '{n} turned off', '{n} turned off'),
    tp(last.back_on, '{n} back on', '{n} back on'),
  ];
  if (last.emails) parts.push(tp(last.emails, '{n} email updated', '{n} emails updated'));
  const words = t('Last run {when}: {parts}.', { when, parts: parts.join(', ') });
  return last.held ? `${words} ${t('The server listed nobody but its owner, so nobody was turned off.')}` : words;
}

export default function KeepInStep({ kind, service, saved, onSaved, onClose }) {
  const sync = saved.sync || {};
  const [form, setForm] = useState({
    new: !!sync.new,
    role_id: sync.role_id ? String(sync.role_id) : '',
    off: !!sync.off,
    emails: !!sync.emails,
  });
  const [skip, setSkip] = useState(() => Object.fromEntries((sync.skip || []).map((s) => [s.ref, s.name])));
  const [roles, setRoles] = useState([]);
  const [people, setPeople] = useState(null);
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let live = true;
    Promise.all([api('/roles'), api(`/settings/media/${kind}/accounts`)])
      .then(([r, a]) => {
        if (!live) return;
        setRoles(r.roles);
        setPeople(a.accounts.filter((p) => !p.owner));
      })
      .catch((err) => live && setError(err.message));
    return () => {
      live = false;
    };
  }, [kind]);

  const body = () => ({
    new: form.new,
    role_id: form.role_id ? Number(form.role_id) : null,
    off: form.off,
    emails: kind === 'plex' && form.emails,
    skip: Object.entries(skip).map(([ref, name]) => ({ ref, name })),
  });

  const act = async (work) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await work();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };
  const save = () => act(async () => {
    onSaved(await api(`/settings/media/${kind}/sync`, { method: 'PUT', body: body() }));
    setNotice(t('Saved.'));
  });
  const runNow = () => act(async () => {
    onSaved(await api(`/settings/media/${kind}/sync`, { method: 'PUT', body: body() }));
    const r = await api(`/settings/media/${kind}/sync/run`, { method: 'POST' });
    const { result, ...all } = r;
    onSaved(all);
    setNotice(lastWords({ ...result, at: new Date().toISOString() }));
  });

  const tick = (p) => (e) => setSkip((all) => {
    const next = { ...all };
    if (e.target.checked) next[p.ref] = p.name;
    else delete next[p.ref];
    return next;
  });
  const lookAlike = sync.last?.look_alike || [];

  return (
    <section aria-label={t('Keep {service} people in step', { service })} className="space-y-3 rounded-lg border border-zinc-700 p-3">
      <div className="flex items-center justify-between gap-2">
        <h3 className="font-medium">{t('Keep {service} people in step', { service })}</h3>
        <button type="button" className="btn-quiet" onClick={onClose}>{t('Close')}</button>
      </div>
      <p className="text-xs text-zinc-500">{t('Once a day, and when you press Save and run now. Nothing is ever deleted.')}</p>
      <label className="flex items-start gap-2 text-sm">
        <input type="checkbox" className="mt-1 shrink-0" checked={form.new} onChange={(e) => setForm({ ...form, new: e.target.checked })} />
        {t('Make users for people new on {service}', { service })}
      </label>
      <label className="block text-sm">
        {t('Role for new users')}
        <select className="field mt-1" value={form.role_id} onChange={(e) => setForm({ ...form, role_id: e.target.value })}>
          <option value="">{t('User (the starting role)')}</option>
          {roles.filter((r) => r.key !== 'user').map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
        </select>
        <span className="mt-1 block text-xs text-zinc-500">{t('Also for users made at a first sign-in or with Import people.')}</span>
      </label>
      <label className="flex items-start gap-2 text-sm">
        <input type="checkbox" className="mt-1 shrink-0" checked={form.off} onChange={(e) => setForm({ ...form, off: e.target.checked })} />
        {t('Turn off the users who lose access to {service}. They come back on if access returns.', { service })}
      </label>
      {kind === 'plex' && (
        <label className="flex items-start gap-2 text-sm">
          <input type="checkbox" className="mt-1 shrink-0" checked={form.emails} onChange={(e) => setForm({ ...form, emails: e.target.checked })} />
          {t('Copy email addresses from Plex, for alert emails. An email someone typed themselves stays.')}
        </label>
      )}
      <fieldset className="space-y-1">
        <legend className="text-sm">{t('Leave these people out')}</legend>
        {!people && !error && <LoadingLines count={2} />}
        {people && people.length === 0 && <p className="text-xs text-zinc-400">{t('{service} has nobody else yet.', { service })}</p>}
        {people && people.map((p) => (
          <label key={p.ref} className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={p.ref in skip} onChange={tick(p)} aria-label={t('Leave out {name}', { name: p.name })} />
            {p.name}
          </label>
        ))}
      </fieldset>
      {sync.last && <p className="text-xs text-zinc-400">{lastWords(sync.last)}</p>}
      {lookAlike.length > 0 && (
        <p className="text-xs text-amber-300">
          {t('These look like users you already have, so none was made: {names}. Link them with Import people.', { names: lookAlike.join(', ') })}
        </p>
      )}
      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      {notice && <p role="status" className="text-sm text-emerald-400">{notice}</p>}
      <div className="flex flex-wrap gap-2">
        <button type="button" className="btn" disabled={busy} onClick={save}>{t('Save')}</button>
        <button type="button" className="btn-quiet" disabled={busy} onClick={runNow}>{t('Save and run now')}</button>
      </div>
    </section>
  );
}
