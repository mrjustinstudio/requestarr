import { useCallback, useEffect, useState } from 'react';
import { api } from '../api.js';
import { whenText } from '../dates.js';
import { startPlex, usePlexReturn } from '../plexSignIn.js';
import { N, t, tp } from '../i18n.js';
import { dateTimeText } from '../dates.js';
import KeepInStep from './SettingsPeopleSync.jsx';
import { useConfirm } from '../confirm.js';
import { useToast } from '../toasts.js';
import EditDialog, { FieldGroup } from '../components/EditDialog.jsx';
import { HIDDEN, NotSetUp, SavedList } from './Connections.jsx';
import { same, useSettingsForm } from '../settingsSave.js';
import { LoadingLines } from '../components/PageStates.jsx';

// Settings, Sign-in (admins): people sign in with their Plex, Jellyfin or
// Emby account, and an admin imports a media server's people as profiles
// (or links them to profiles that already exist).

// keyHelp is shown with t().
const SERVERS = [
  {
    kind: 'jellyfin',
    name: 'Jellyfin',
    keyHelp: N('In Jellyfin’s dashboard: API Keys, then +. Name it Requestarr.'),
  },
  {
    kind: 'emby',
    name: 'Emby',
    keyHelp: N('In Emby’s settings: Advanced, API Keys, then New API Key. Name it Requestarr.'),
  },
];

function Switches({ service, value, onChange, who }) {
  return (
    <fieldset className="space-y-2">
      <legend className="sr-only">{t('{service} sign-in', { service })}</legend>
      <label className="flex items-start gap-2 text-sm">
        <input type="checkbox" className="mt-1 shrink-0" checked={value.signin}
          onChange={(e) => onChange({ ...value, signin: e.target.checked })} />
        {t('Let people sign in with {service}', { service })}
      </label>
      <label className="flex items-start gap-2 text-sm">
        <input type="checkbox" className="mt-1 shrink-0" checked={value.new_profiles}
          aria-describedby={`${service}-new-about`}
          onChange={(e) => onChange({ ...value, new_profiles: e.target.checked })} />
        {t('Make a user for {who} the first time they sign in', { who })}
      </label>
      <p id={`${service}-new-about`} className="pl-6 text-xs text-zinc-500">
        {t('Off: only people you import, or who link their own account on My account, can sign in.')}
      </p>
    </fieldset>
  );
}

// The media server's people: each is imported as a new profile, or linked
// to a profile that already exists (one with the same name is suggested).
function ImportPeople({ kind, service, onClose }) {
  const [rows, setRows] = useState(null);
  const [profiles, setProfiles] = useState([]);
  const [picks, setPicks] = useState({});
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);

  const fetchAll = useCallback(() => Promise.all([api(`/settings/media/${kind}/accounts`), api('/users')]), [kind]);
  const show = useCallback(
    ([list, users]) => {
      setRows(list.accounts);
      setProfiles(users.filter((u) => !(u.media || []).some((l) => l.kind === kind)));
      const fresh = {};
      for (const a of list.accounts) {
        if (!a.linked_to && !a.disabled) fresh[a.ref] = { on: true, profile: a.match ? String(a.match.id) : '' };
      }
      setPicks(fresh);
    },
    [kind],
  );

  useEffect(() => {
    let live = true;
    fetchAll()
      .then((d) => live && show(d))
      .catch((err) => live && setError(err.message));
    return () => {
      live = false;
    };
  }, [fetchAll, show]);

  const chosen = Object.entries(picks).filter(([, p]) => p.on);

  const run = async () => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const accounts = chosen.map(([ref, p]) => ({ ref, profile_id: p.profile ? Number(p.profile) : null }));
      const r = await api(`/settings/media/${kind}/import`, { method: 'POST', body: { accounts } });
      setNotice(
        r.skipped
          ? tp(r.made, 'Made {n} new user, linked {linked}, skipped {skipped}.', 'Made {n} new users, linked {linked}, skipped {skipped}.', { linked: r.linked, skipped: r.skipped })
          : tp(r.made, 'Made {n} new user, linked {linked}.', 'Made {n} new users, linked {linked}.', { linked: r.linked }),
      );
      show(await fetchAll());
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const set = (ref, change) => setPicks((all) => ({ ...all, [ref]: { ...all[ref], ...change } }));

  return (
    <section aria-label={t('Import {service} people', { service })} className="space-y-3 rounded-lg border border-zinc-700 p-3">
      <div className="flex items-center justify-between gap-2">
        <h3 className="font-medium">{t('Import people from {service}', { service })}</h3>
        <button type="button" className="btn-quiet" onClick={onClose}>{t('Close')}</button>
      </div>
      {!rows && !error && <LoadingLines />}
      {rows && rows.length === 0 && <p className="text-sm text-zinc-400">{t('{service} has nobody to import.', { service })}</p>}
      {rows && rows.length > 0 && (
        <ul className="divide-y divide-zinc-800" aria-label={t('{service} people', { service })}>
          {rows.map((a) => (
            <li key={a.ref} className="flex flex-wrap items-center justify-between gap-2 py-2 text-sm">
              <label className="flex min-w-0 items-center gap-2">
                <input type="checkbox" aria-label={t('Import {name}', { name: a.name })} disabled={!picks[a.ref]}
                  checked={!!picks[a.ref]?.on} onChange={(e) => set(a.ref, { on: e.target.checked })} />
                <span className="truncate">{a.owner ? t('{name} (owner)', { name: a.name }) : a.name}</span>
              </label>
              {a.linked_to ? (
                <span className="text-xs text-zinc-500">{t('Linked to {name}', { name: a.linked_to.username })}</span>
              ) : a.disabled ? (
                <span className="text-xs text-zinc-500">{t('Turned off on {service}', { service })}</span>
              ) : (
                <select className="field w-auto py-1 text-sm" aria-label={t('User for {name}', { name: a.name })}
                  value={picks[a.ref]?.profile ?? ''} onChange={(e) => set(a.ref, { profile: e.target.value })}>
                  <option value="">{t('New user')}</option>
                  {profiles.map((u) => (
                    <option key={u.id} value={String(u.id)}>
                      {a.match?.id === u.id
                        ? t('Link to {name} (same name)', { name: u.username })
                        : t('Link to {name}', { name: u.username })}
                    </option>
                  ))}
                </select>
              )}
            </li>
          ))}
        </ul>
      )}
      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      {notice && <p className="text-sm text-emerald-400">{notice}</p>}
      {rows && rows.length > 0 && (
        <button type="button" className="btn" disabled={busy || chosen.length === 0} onClick={run}>
          {t('Import {count}', { count: chosen.length })}
        </button>
      )}
    </section>
  );
}

// The library's last read: what it found and when, or what went wrong.
// Movies, shows and albums on the server then say "Play on Plex". A copy
// read before albums were has no album count yet.
export function LibraryLine({ service, library }) {
  if (!library) return null;
  if (library.error) {
    return <p className="text-sm text-amber-300">{t('Couldn’t read the {service} library: {error}', { service, error: library.error })}</p>;
  }
  if (!library.read_at) {
    return <p className="text-sm text-zinc-500">{t('The {service} library is read within the hour, then every hour.', { service })}</p>;
  }
  const when = dateTimeText(library.read_at);
  return (
    <p className="text-sm text-zinc-400">
      {library.albums
        ? t('Library: {movies}, {shows} and {albums}, read {when}. They say “Play on {service}”.', {
          movies: tp(library.movies, '{n} movie', '{n} movies'),
          shows: tp(library.shows, '{n} show', '{n} shows'),
          albums: tp(library.albums, '{n} album', '{n} albums'),
          when,
          service,
        })
        : t('Library: {movies} and {shows}, read {when}. They say “Play on {service}”.', {
          movies: tp(library.movies, '{n} movie', '{n} movies'),
          shows: tp(library.shows, '{n} show', '{n} shows'),
          when,
          service,
        })}
    </p>
  );
}

const onOff = (on) => (on ? t('On') : t('Off'));

function PlexCard({ saved, onSaved }) {
  const ask = useConfirm();
  const toast = useToast();
  const [servers, setServers] = useState(null);
  const start = () => ({
    machine_id: saved.machine_id || '',
    signin: saved.machine_id ? saved.signin : true,
    new_profiles: saved.new_profiles,
    url: saved.url || '',
  });
  const [form, setForm] = useState(start);
  const [open, setOpen] = useState(false);
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);
  const [importing, setImporting] = useState(false);
  const [keeping, setKeeping] = useState(false);

  const connected = saved.connected;
  const account = saved.account;
  useEffect(() => {
    if (!connected) return undefined;
    let live = true;
    api('/settings/media/plex/servers')
      .then((r) => {
        if (!live) return;
        setServers(r.servers);
        setForm((f) => ({ ...f, machine_id: f.machine_id || r.servers[0]?.id || '' }));
      })
      .catch((err) => live && setError(err.message));
    return () => {
      live = false;
    };
    // A different account (connected again) can own other servers.
  }, [connected, account]);

  const onConnected = useCallback(
    async (r) => {
      onSaved(await api('/settings/media'));
      const account = r.connected.account;
      setNotice(r.connected.linked
        ? t('Connected as {account}. Your account signs in with it too.', { account })
        : t('Connected as {account}.', { account }));
    },
    [onSaved],
  );
  const plex = usePlexReturn('connect', onConnected);

  const act = async (work) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    plex.setError(null);
    try {
      return await work();
    } catch (err) {
      setError(err.message);
      return null;
    } finally {
      setBusy(false);
    }
  };

  const connect = () => act(() => startPlex('connect'));
  const close = () => {
    setForm((f) => ({ ...start(), machine_id: saved.machine_id || f.machine_id }));
    setError(null);
    setNotice(null);
    setOpen(false);
  };
  const test = () => act(async () => {
    const r = await api('/settings/media/plex/test', { method: 'POST', body: { machine_id: form.machine_id, url: form.url } });
    setNotice(r.url
      ? t('{server} answers at {url}.', { server: r.server_name, url: r.url })
      : t('Found {server}. Its address is found through plex.tv.', { server: r.server_name }));
  });
  const save = () => act(async () => {
    onSaved(await api('/settings/media/plex', { method: 'PUT', body: form }));
    setOpen(false);
    toast.done(t('Saved.'));
  });
  const disconnect = async () => {
    const sure = await ask({
      title: t('Disconnect Plex?'),
      body: t('Nobody can sign in with Plex until it’s connected again.'),
      confirm: t('Disconnect'),
    });
    if (!sure) return;
    act(async () => {
      onSaved(await api('/settings/media/plex', { method: 'DELETE' }));
      setServers(null);
      setOpen(false);
      toast.done(t('Plex is disconnected. Linked accounts are kept for when you connect it again.'));
    });
  };
  const edit = () => {
    setError(null);
    setNotice(null);
    setOpen(true);
  };

  const address = saved.url || (saved.found_url
    ? t('Found through plex.tv ({url})', { url: saved.found_url })
    : t('Found through plex.tv'));

  return (
    <section aria-labelledby="plex-title" className="card space-y-3">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 id="plex-title" className="text-lg font-medium">Plex</h2>
          <p className="mt-1 text-sm text-zinc-400">
            {t('People sign in on plex.tv’s own page, so Requestarr never sees a Plex password. Only people your Plex server is shared with can sign in.')}
          </p>
        </div>
        {connected && saved.machine_id && !open && (
          <button type="button" className="btn-quiet shrink-0" aria-label={t('Edit {title}', { title: 'Plex' })} onClick={edit}>{t('Edit')}</button>
        )}
      </div>
      {plex.waiting && (
        <div role="status" className="flex items-center gap-3 text-sm text-zinc-400">
          {t('Finishing the Plex connection…')}
          <button type="button" className="btn-quiet" onClick={plex.cancel}>{t('Cancel')}</button>
        </div>
      )}
      {!connected ? (
        <NotSetUp onSetUp={connect} label={t('Connect Plex')} action={t('Connect Plex')} busy={busy || plex.waiting}>
          {t('Sign in with the Plex account that owns your server.')}
        </NotSetUp>
      ) : !saved.machine_id ? (
        <NotSetUp onSetUp={edit} label={t('Pick the Plex server')} action={t('Pick the Plex server')}>
          {t('Connected as {account}.', { account: saved.account })} {t('Pick which of its servers people sign in to.')}
        </NotSetUp>
      ) : (
        <SavedList
          rows={[
            [t('Account'), saved.account],
            [t('Server'), saved.server_name || saved.machine_id],
            [t('Address'), address],
            [t('Sign-in'), onOff(saved.signin)],
            [t('New users'), onOff(saved.new_profiles)],
            saved.linked > 0 && [t('Linked'), tp(saved.linked, '{n} user', '{n} users')],
          ]}
        />
      )}
      {saved.ready && <LibraryLine service="Plex" library={saved.library} />}
      {connected && (
        <div className="flex flex-wrap gap-2">
          {saved.ready && (
            <button type="button" className="btn-quiet" onClick={() => setImporting((v) => !v)}>{t('Import people')}</button>
          )}
          {saved.ready && (
            <button type="button" className="btn-quiet" aria-expanded={keeping} onClick={() => setKeeping((v) => !v)}>{t('Keep people in step')}</button>
          )}
          <button type="button" className="btn-quiet" disabled={busy || plex.waiting} onClick={connect}>{t('Connect again')}</button>
        </div>
      )}
      {!open && (error || plex.error) && <p role="alert" className="text-sm text-red-400">{error || plex.error}</p>}
      {!open && notice && <p role="status" className="text-sm text-emerald-400">{notice}</p>}
      {importing && <ImportPeople kind="plex" service="Plex" onClose={() => setImporting(false)} />}
      {keeping && <KeepInStep kind="plex" service="Plex" saved={saved} onSaved={onSaved} onClose={() => setKeeping(false)} />}
      {open && (
        <EditDialog title={saved.machine_id ? t('Edit {title}', { title: 'Plex' }) : t('Pick the Plex server')}
          onClose={close} onSave={save} onTest={test} onDelete={disconnect} deleteLabel={t('Disconnect')}
          busy={busy} canSave={!!form.machine_id} canTest={!!form.machine_id} error={error} notice={notice}>
          <FieldGroup title={t('Server')}>
            <p className="text-sm">{t('Connected as {account}.', { account: <span className="font-medium">{saved.account}</span> })}</p>
            {servers && servers.length === 0 && (
              <p className="text-sm text-amber-300">{t('This Plex account doesn’t own a server. Connect with the owner’s account.')}</p>
            )}
            {servers && servers.length > 0 && (
              <label className="block space-y-1 text-sm">
                <span>{t('Plex server')}</span>
                <select className="field" value={form.machine_id} data-autofocus
                  onChange={(e) => setForm({ ...form, machine_id: e.target.value })}>
                  {servers.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
                </select>
              </label>
            )}
            <label className="block space-y-1 text-sm">
              <span>{t('Server address (optional)')}</span>
              <input className="field" placeholder="http://192.168.1.10:32400" value={form.url}
                aria-describedby="plex-url-about" onChange={(e) => setForm({ ...form, url: e.target.value })} />
            </label>
            <p id="plex-url-about" className="text-xs text-zinc-500">
              {t('Requestarr reads the server’s library to link to what’s on Plex.')}{' '}
              {saved.found_url
                ? t('Blank finds the address through plex.tv (found {url}).', { url: saved.found_url })
                : t('Blank finds the address through plex.tv.')}
            </p>
          </FieldGroup>
          <FieldGroup title={t('Sign-in')}>
            <Switches service="Plex" value={form} onChange={setForm} who={t('someone the server is shared with')} />
          </FieldGroup>
        </EditDialog>
      )}
    </section>
  );
}

function ServerCard({ server, saved, onSaved }) {
  const ask = useConfirm();
  const toast = useToast();
  const { kind, name } = server;
  const start = () => ({
    url: saved.url || '',
    api_key: '',
    signin: saved.url ? saved.signin : true,
    new_profiles: saved.new_profiles,
    play_url: saved.play_url || '',
  });
  const [form, setForm] = useState(start);
  const [open, setOpen] = useState(false);
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);
  const [importing, setImporting] = useState(false);
  const [keeping, setKeeping] = useState(false);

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

  const body = () => ({ ...form, api_key: form.api_key.trim() || null });
  const close = () => {
    setForm(start());
    setError(null);
    setNotice(null);
    setOpen(false);
  };
  const test = () =>
    act(async () => {
      const r = await api(`/settings/media/${kind}/test`, { method: 'POST', body: body() });
      setNotice(tp(r.users, 'Found {server} ({name} {version}) with {n} person.', 'Found {server} ({name} {version}) with {n} people.', {
        server: r.server_name,
        name,
        version: r.version,
      }));
    });
  const save = () =>
    act(async () => {
      const r = await api(`/settings/media/${kind}`, { method: 'PUT', body: body() });
      onSaved(r);
      setForm((f) => ({ ...f, api_key: '' }));
      setOpen(false);
      toast.done(r.links_removed
        ? tp(r.links_removed, 'Saved. It’s a different server, so {n} old link was removed.', 'Saved. It’s a different server, so {n} old links were removed.')
        : t('Saved.'));
    });
  const disconnect = async () => {
    const sure = await ask({
      title: t('Disconnect {name}?', { name }),
      body: t('Nobody can sign in with {name} until it’s set up again.', { name }),
      confirm: t('Disconnect'),
    });
    if (!sure) return;
    act(async () => {
      onSaved(await api(`/settings/media/${kind}`, { method: 'DELETE' }));
      setForm({ url: '', api_key: '', signin: true, new_profiles: true, play_url: '' });
      setOpen(false);
      toast.done(t('{name} is disconnected. Linked accounts are kept for when you set it up again.', { name }));
    });
  };
  const edit = () => {
    setError(null);
    setNotice(null);
    setOpen(true);
  };

  return (
    <section aria-labelledby={`${kind}-title`} className="card space-y-3">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 id={`${kind}-title`} className="text-lg font-medium">{name}</h2>
          <p className="mt-1 text-sm text-zinc-400">
            {t('People type their {name} user name and password on the sign-in page. Requestarr passes them to {name} and doesn’t keep them.', { name })}
          </p>
        </div>
        {saved.ready && !open && (
          <button type="button" className="btn-quiet shrink-0" aria-label={t('Edit {title}', { title: name })} onClick={edit}>{t('Edit')}</button>
        )}
      </div>
      {saved.ready ? (
        <SavedList
          rows={[
            [t('Server'), saved.server_name],
            [t('Address'), saved.url],
            [t('API key'), saved.api_key_set ? t(HIDDEN) : t('Not set')],
            [t('Address people open'), saved.play_url || t('Same as above')],
            [t('Sign-in'), onOff(saved.signin)],
            [t('New users'), onOff(saved.new_profiles)],
            saved.linked > 0 && [t('Linked'), tp(saved.linked, '{n} user', '{n} users')],
          ]}
        />
      ) : (
        <NotSetUp onSetUp={edit} label={t('Set up {title}', { title: name })} />
      )}
      {saved.ready && <LibraryLine service={name} library={saved.library} />}
      {saved.ready && (
        <div className="flex flex-wrap gap-2">
          <button type="button" className="btn-quiet" onClick={() => setImporting((v) => !v)}>{t('Import people')}</button>
          <button type="button" className="btn-quiet" aria-expanded={keeping} onClick={() => setKeeping((v) => !v)}>{t('Keep people in step')}</button>
        </div>
      )}
      {!open && error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      {importing && <ImportPeople kind={kind} service={name} onClose={() => setImporting(false)} />}
      {keeping && <KeepInStep kind={kind} service={name} saved={saved} onSaved={onSaved} onClose={() => setKeeping(false)} />}
      {open && (
        <EditDialog title={saved.ready ? t('Edit {title}', { title: name }) : t('Set up {title}', { title: name })}
          onClose={close} onSave={save} onTest={test} canTest={!!form.url} canSave={!!form.url} busy={busy}
          onDelete={saved.ready || saved.api_key_set ? disconnect : null} deleteLabel={t('Disconnect')}
          error={error} notice={notice}>
          <FieldGroup title={t('Connection')}>
            <label className="block space-y-1 text-sm">
              <span>{t('Address')}</span>
              <input className="field" placeholder="http://192.168.1.10:8096" value={form.url} data-autofocus
                onChange={(e) => setForm({ ...form, url: e.target.value })} />
            </label>
            <label className="block space-y-1 text-sm">
              <span>{t('API key')}</span>
              <input className="field" type="password" autoComplete="off" aria-describedby={`${kind}-key-about`}
                placeholder={saved.api_key_set ? t('Saved. Paste a new one to change it.') : ''} value={form.api_key}
                onChange={(e) => setForm({ ...form, api_key: e.target.value })} />
            </label>
            <p id={`${kind}-key-about`} className="text-xs text-zinc-500">
              {t(server.keyHelp)} {t('It’s used to list {name}’s people for importing.', { name })}
            </p>
            <label className="block space-y-1 text-sm">
              <span>{t('Address people open (optional)')}</span>
              <input className="field" placeholder="https://watch.example.org" value={form.play_url}
                aria-describedby={`${kind}-play-about`} onChange={(e) => setForm({ ...form, play_url: e.target.value })} />
            </label>
            <p id={`${kind}-play-about`} className="text-xs text-zinc-500">
              {t('For “Play on {name}” links, when people open {name} at another address than the one above. Blank uses the one above.', { name })}
            </p>
          </FieldGroup>
          <FieldGroup title={t('Sign-in')}>
            <Switches service={name} value={form} onChange={setForm} who={t('anyone with a {name} account', { name })} />
          </FieldGroup>
        </EditDialog>
      )}
    </section>
  );
}

// What each profile watched on Plex, read from the server's play history.
// "No longer needed" and "Watch as you go" go by it.
function WatchHistoryCard() {
  const [data, setData] = useState(null);
  const [on, setOn] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    api('/settings/watching')
      .then((d) => {
        setData(d);
        setOn(d.on);
      })
      .catch((err) => setError(err.message));
  }, []);

  useSettingsForm('watching', {
    dirty: on !== null && on !== data.on,
    save: async () => {
      setError(null);
      try {
        const d = await api('/settings/watching', { method: 'PUT', body: { on } });
        setData(d);
        setOn(d.on);
      } catch (err) {
        setError(err.message);
        throw err;
      }
    },
    discard: () => {
      setOn(data.on);
      setError(null);
    },
  });

  const read = data?.read_at ? whenText(data.read_at) : null;
  return (
    <section aria-labelledby="watching-title" className="card space-y-3">
      <div>
        <h2 id="watching-title" className="text-lg font-medium">{t('Watch history')}</h2>
        <p className="mt-1 text-sm text-zinc-400">
          {t('Requestarr reads your Plex server’s play history every 15 minutes, for the users linked to a Plex account, so it knows who has watched what. Nothing is removed because of it without you.')}
        </p>
      </div>
      {data && (
        <>
          <label className="flex min-h-11 cursor-pointer items-center gap-3 text-sm">
            <input type="checkbox" className="size-5 accent-amber-400" checked={on}
              onChange={(e) => setOn(e.target.checked)} />
            {t('Read what people watch on Plex (off forgets what was read)')}
          </label>
          {on && !data.plex && <p className="text-sm text-zinc-400">{t('Connect Plex above first.')}</p>}
          {data.on && data.plex && (
            <div className="space-y-2 text-sm">
              <p className="text-zinc-400">{read ? t('Last read {when}.', { when: read }) : t('Not read yet: it is read a minute after start-up, then every 15 minutes.')}</p>
              {data.owner?.account && (
                <p>
                  {data.owner.profile
                    ? t('The server owner’s plays ({account}) go to {profile}.', {
                        account: data.owner.account,
                        profile: <strong>{data.owner.profile}</strong>,
                      })
                    : t('The server owner’s plays ({account}) go to no user: link the owner’s Plex account on My account.', {
                        account: data.owner.account,
                      })}
                </p>
              )}
              {data.profiles.length > 0 && (
                <ul aria-label={t('Watched, by user')} className="space-y-1">
                  {data.profiles.map((p) => (
                    <li key={p.id} className="flex justify-between gap-3">
                      <span>{p.name}</span>
                      <span className="text-zinc-400">{tp(p.watched, '{n} movie or episode', '{n} movies and episodes')}</span>
                    </li>
                  ))}
                </ul>
              )}
              {data.unmatched.length > 0 && (
                <p className="text-amber-300">
                  {t('Not linked to a user, so not read: {names}. Each person can link Plex on My account, or use Import people under Plex.', {
                    names: data.unmatched.join(', '),
                  })}
                </p>
              )}
            </div>
          )}
        </>
      )}
      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
    </section>
  );
}

// Watch as you go: how far ahead long shows stay, when they pause, and
// whether seasons people finished are freed up without asking.
function WatchAlongCard() {
  const [data, setData] = useState(null);
  const [form, setForm] = useState(null);
  const [error, setError] = useState(null);

  const take = (d) => {
    setData(d);
    setForm({ ahead: d.ahead, pause_weeks: String(d.pause_weeks), auto_free: d.auto_free });
  };

  useEffect(() => {
    api('/settings/along')
      .then(take)
      .catch((err) => setError(err.message));
  }, []);

  const startForm = data && { ahead: data.ahead, pause_weeks: String(data.pause_weeks), auto_free: data.auto_free };
  const { formProps } = useSettingsForm('along', {
    dirty: !!form && !same(form, startForm),
    save: async () => {
      const weeks = Number(form.pause_weeks);
      if (!Number.isInteger(weeks) || weeks < 1 || weeks > 52) {
        const wrong = t('Pause after 1 to 52 weeks.');
        setError(wrong);
        throw new Error(wrong);
      }
      setError(null);
      try {
        take(await api('/settings/along', { method: 'PUT', body: { ...data, ...form, pause_weeks: weeks } }));
      } catch (err) {
        setError(err.message);
        throw err;
      }
    },
    discard: () => {
      setForm(startForm);
      setError(null);
    },
  });

  return (
    <section aria-labelledby="along-title" className="card space-y-3">
      <div>
        <h2 id="along-title" className="text-lg font-medium">{t('Watch as you go')}</h2>
        <p className="mt-1 text-sm text-zinc-400">
          {t('Someone asking for a show with 4 or more seasons can pick Watch as you go. It starts with the first seasons, and when they finish one on Plex, Sonarr gets the next. Seasons they finished go on Free up space. It needs watch history on, and their account linked to Plex.')}
        </p>
      </div>
      {form && (
        <form className="space-y-3 text-sm" aria-label={t('Watch as you go')} {...formProps}>
          <label className="block max-w-xs text-zinc-400">
            {t('Seasons ahead')}
            <select className="field mt-1" value={form.ahead} onChange={(e) => setForm({ ...form, ahead: Number(e.target.value) })}>
              {[1, 2, 3].map((n) => <option key={n} value={n}>{tp(n, '{n} season', '{n} seasons')}</option>)}
            </select>
          </label>
          <label className="block max-w-xs text-zinc-400">
            {t('Pause after this many weeks without watching')}
            <input type="number" min="1" max="52" className="field mt-1" value={form.pause_weeks}
              onChange={(e) => setForm({ ...form, pause_weeks: e.target.value })} />
          </label>
          <label className="flex min-h-11 cursor-pointer items-center gap-3">
            <input type="checkbox" className="size-5 accent-amber-400" checked={form.auto_free}
              onChange={(e) => setForm({ ...form, auto_free: e.target.checked })} />
            {t('Free up finished seasons without asking me (off: they wait on Free up space)')}
          </label>
        </form>
      )}
      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
    </section>
  );
}

// Sign-in from a reverse proxy's header: Authelia, Authentik, oauth2-proxy
// and the like sign people in, and the proxy says who they are.
// The proxy settings as the form holds them.
function formOf(d) {
  return {
    on: d.on, header: d.header || '', email_header: d.email_header || '',
    new_profiles: d.new_profiles, sign_out_url: d.sign_out_url || '',
  };
}

function ProxySignInCard() {
  const [data, setData] = useState(null);
  const [form, setForm] = useState(null);
  const [error, setError] = useState(null);
  const { showAdvanced, formProps } = useSettingsForm('proxy', {
    dirty: !!form && !same(form, data && formOf(data)),
    save: async () => {
      setError(null);
      try {
        take(await api('/settings/proxy-sign-in', {
          method: 'PUT',
          body: { ...form, email_header: form.email_header || null, sign_out_url: form.sign_out_url || null },
        }));
      } catch (err) {
        setError(err.message);
        throw err;
      }
    },
    discard: () => {
      setForm(formOf(data));
      setError(null);
    },
  });

  function take(d) {
    setData(d);
    setForm(formOf(d));
  }

  useEffect(() => {
    api('/settings/proxy-sign-in')
      .then((d) => {
        setData(d);
        setForm(formOf(d));
      })
      .catch((err) => setError(err.message));
  }, []);

  const field = (name) => ({
    value: form[name],
    onChange: (e) => setForm({ ...form, [name]: e.target.value }),
  });
  const seen = data?.seen;
  return (
    <section aria-labelledby="proxy-title" className="card space-y-3">
      <div>
        <h2 id="proxy-title" className="text-lg font-medium">{t('Sign in through your proxy')}</h2>
        <p className="mt-1 text-sm text-zinc-400">
          {t('If Authelia, Authentik, oauth2-proxy or another sign-in service sits in front of Requestarr, the people it signs in are signed in here too. Requestarr trusts the user name your proxy puts in a header, so the header only counts from the addresses in REQUESTARR_TRUSTED_PROXIES.')}
        </p>
      </div>
      {data && form && (
        <form {...formProps} aria-label={t('Sign in through your proxy')} className="space-y-3 text-sm">
          <div aria-label={t('What this page brought')} className="rounded-md bg-zinc-900/60 p-3">
            {seen.wildcard ? (
              <p className="text-amber-300">{t('REQUESTARR_TRUSTED_PROXIES is *, which this can’t use. Name your proxy’s address instead.')}</p>
            ) : seen.through_proxy ? (
              <p className="text-emerald-400">
                {seen.name
                  ? t('This page came through a trusted proxy, and the header says {name}.', { name: <strong>{seen.name}</strong> })
                  : t('This page came through a trusted proxy, but the header was empty.')}
              </p>
            ) : (
              <p className="text-amber-300">
                {t('This page didn’t come through a trusted proxy. Trusted now: {list}. Set REQUESTARR_TRUSTED_PROXIES to your proxy’s address, then open this page through it.', { list: data.trusted_proxies })}
              </p>
            )}
          </div>
          <label className="block max-w-md text-zinc-400">
            {t('Header with the user name')}
            <input className="field mt-1" placeholder="Remote-User" {...field('header')} />
            <span className="mt-1 block text-xs">{t('Authelia: Remote-User. Authentik: X-authentik-username. oauth2-proxy: X-Auth-Request-User.')}</span>
          </label>
          {/* Shown when saved ones are set too, from what's saved, so a box doesn't vanish while it's emptied. */}
          {(showAdvanced || data.email_header || data.sign_out_url) && (
          <>
          <label className="block max-w-md text-zinc-400">
            {t('Header with the email (optional)')}
            <input className="field mt-1" placeholder="Remote-Email" {...field('email_header')} />
            <span className="mt-1 block text-xs">{t('Kept for the alerts of new users. They turn email alerts on themselves.')}</span>
          </label>
          <label className="block max-w-md text-zinc-400">
            {t('Sign-out address (optional)')}
            <input className="field mt-1" type="url" placeholder="https://auth.example.com/logout" {...field('sign_out_url')} />
            <span className="mt-1 block text-xs">{t('Where Sign out goes, so people sign out of the proxy too. Without it, Sign out is hidden for them.')}</span>
          </label>
          </>
          )}
          <label className="flex min-h-11 cursor-pointer items-center gap-3">
            <input type="checkbox" className="size-5 accent-amber-400" checked={form.new_profiles}
              onChange={(e) => setForm({ ...form, new_profiles: e.target.checked })} />
            {t('Make a user for someone new (off: only names that match a user here)')}
          </label>
          <label className="flex min-h-11 cursor-pointer items-center gap-3">
            <input type="checkbox" className="size-5 accent-amber-400" checked={form.on}
              onChange={(e) => setForm({ ...form, on: e.target.checked })} />
            {t('Sign people in from the header')}
          </label>
          <p className="text-amber-300">
            {t('Your proxy must remove this header from visitors’ own requests, on every address it lets through without signing in. Otherwise anyone could send it.')}
          </p>
        </form>
      )}
      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
    </section>
  );
}

export default function SignInSection() {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    api('/settings/media')
      .then(setData)
      .catch((err) => setError(err.message));
  }, []);

  const onSaved = useCallback((all) => {
    const rest = { ...all };
    delete rest.links_removed;
    setData(rest);
  }, []);

  return (
    <div className="space-y-6">
      <p className="max-w-3xl text-sm text-zinc-400">
        {t('Let people sign in with the account they already use for watching. Requestarr users with their own password keep working. Someone can link their Requestarr account to it on My account, or you can import everyone at once.')}
      </p>
      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      {data && (
        <div className="grid grid-cols-1 items-start gap-6 lg:grid-cols-2 min-[112.5rem]:grid-cols-3">
          <PlexCard saved={data.plex} onSaved={onSaved} />
          {SERVERS.map((s) => <ServerCard key={s.kind} server={s} saved={data[s.kind]} onSaved={onSaved} />)}
          <ProxySignInCard />
          <WatchHistoryCard />
          <WatchAlongCard />
        </div>
      )}
    </div>
  );
}
