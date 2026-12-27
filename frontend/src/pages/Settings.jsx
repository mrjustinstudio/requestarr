import { useEffect, useRef, useState } from 'react';
import { Link, NavLink, Navigate, Route, Routes, useLocation, useNavigate } from 'react-router';
import { api } from '../api.js';
import { KINDS, KIND_LABEL, fromLimit, toLimit } from '../kinds.js';
import { useEvenCards } from '../evenCards.js';
import ServiceCard, { CardBody, CardHead, HIDDEN, SERVICES, SavedList, useFocusOnEdit } from './Connections.jsx';

// Settings comes in sections, each at its own address (/settings/email...).
const SECTIONS = [
  { to: 'connections', label: 'Connections' },
  { to: 'requests', label: 'Requests' },
  { to: 'email', label: 'Email' },
  { to: 'apps', label: 'Apps' },
  { to: 'ombi', label: 'Ombi' },
];

// Tabs on one line; a phone gets a drop-down instead, so nothing wraps.
function SectionMenu() {
  const { pathname } = useLocation();
  const navigate = useNavigate();
  const current = SECTIONS.find((s) => pathname.startsWith(`/settings/${s.to}`))?.to || SECTIONS[0].to;
  return (
    <>
      <select className="field sm:hidden" aria-label="Settings section" value={current}
        onChange={(e) => navigate(`/settings/${e.target.value}`)}>
        {SECTIONS.map((s) => <option key={s.to} value={s.to}>{s.label}</option>)}
      </select>
      {/* The grey line is a shadow, not a border, so the tabs' underline sits on
          it without spilling out of the row (which would show a scroll bar). */}
      <nav aria-label="Settings sections"
        className="hidden overflow-x-auto shadow-[inset_0_-1px_0_rgb(39,39,42)] sm:flex">
        {SECTIONS.map((s) => (
          <NavLink key={s.to} to={`/settings/${s.to}`}
            className={({ isActive }) =>
              `shrink-0 whitespace-nowrap border-b-2 px-4 py-2 text-sm transition ${
                isActive ? 'border-amber-400 text-amber-300' : 'border-transparent text-zinc-400 hover:text-zinc-100'
              }`
            }>
            {s.label}
          </NavLink>
        ))}
      </nav>
    </>
  );
}

export default function Settings() {
  return (
    <div className="space-y-6">
      <SectionMenu />
      <Routes>
        <Route path="connections" element={<ConnectionsSection />} />
        <Route path="requests" element={(
          <div className="grid gap-6 lg:grid-cols-2">
            <LimitsForm />
            <TrackingCard />
          </div>
        )} />
        <Route path="email" element={<div className="max-w-4xl"><EmailCard /></div>} />
        <Route path="apps" element={<div className="max-w-4xl"><AppsCard /></div>} />
        <Route path="ombi" element={<div className="max-w-4xl"><OmbiCard /></div>} />
        <Route path="*" element={<Navigate to="/settings/connections" replace />} />
      </Routes>
      <Version />
    </div>
  );
}

// The server's version (from its package), for bug reports.
function Version() {
  const [version, setVersion] = useState(null);
  useEffect(() => {
    api('/system/status')
      .then((s) => setVersion(s?.version || null))
      .catch(() => {});
  }, []);
  if (!version) return null;
  return <p className="text-xs text-zinc-500">Requestarr {version}</p>;
}

function ConnectionsSection() {
  const [services, setServices] = useState(null);
  const [error, setError] = useState(null);
  const grid = useEvenCards();

  useEffect(() => {
    api('/settings/services')
      .then(setServices)
      .catch((err) => setError(err.message));
  }, []);

  return (
    <div className="space-y-6">
      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      <div ref={grid} className="grid items-start gap-6 lg:grid-cols-2 min-[112.5rem]:grid-cols-3">
        {services && SERVICES.filter((s) => s in services).map((s) => (
          <ServiceCard key={s} service={s} saved={services[s]}
            onSaved={(name, out) => setServices((all) => ({ ...all, [name]: out }))} />
        ))}
        <TmdbCard />
      </div>
    </div>
  );
}

const APP_NAME = { radarr: 'Radarr', sonarr: 'Sonarr', bindarr: 'Bindarr', arcadarr: 'Arcadarr' };
const WHERE_HOOK = {
  radarr: 'Radarr: Settings, Connect, +, Webhook. Tick On Grab, On Import and On Upgrade, method POST.',
  sonarr: 'Sonarr: Settings, Connect, +, Webhook. Tick On Grab, On Import and On Upgrade, method POST.',
  bindarr: 'Bindarr: Settings, Notifications, Generic webhook URL, with the grab and import events on.',
  arcadarr: 'Arcadarr: Settings, Notifications, Generic webhook, URL.',
};

function lastLine(name, last) {
  if (!last) return `${APP_NAME[name]}: not checked yet`;
  const when = new Date(last.at).toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' });
  let text = `${APP_NAME[name]}: ${last.checked} checked at ${when}`;
  if (last.changed) text += `, ${last.changed} moved on`;
  if (last.problems.length) text += ` · ${last.problems[0]}`;
  return text;
}

// How requests are followed to "ready": the regular check, "Check now",
// and the webhook addresses for each app.
function TrackingCard() {
  const [info, setInfo] = useState(null);
  const [error, setError] = useState(null);
  const [result, setResult] = useState(null);
  const [busy, setBusy] = useState(false);
  const [copied, setCopied] = useState(null);

  useEffect(() => {
    api('/settings/tracking')
      .then(setInfo)
      .catch((err) => setError(err.message));
  }, []);

  const checkNow = async () => {
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      const r = await api('/settings/tracking/check', { method: 'POST' });
      setResult(
        `Checked ${r.checked} ${r.checked === 1 ? 'request' : 'requests'}: ${r.changed} moved on, ${r.ready} ready.` +
          (r.problems.length ? ` ${r.problems.join(' ')}` : ''),
      );
      setInfo(await api('/settings/tracking'));
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const newAddresses = async () => {
    if (!window.confirm('Make new webhook addresses? The old ones stop working, so paste the new ones into each app.')) return;
    try {
      setInfo(await api('/settings/tracking/new-token', { method: 'POST' }));
      setCopied(null);
    } catch (err) {
      setError(err.message);
    }
  };

  const copy = async (name, url) => {
    try {
      await navigator.clipboard.writeText(url);
      setCopied(name);
    } catch {
      setCopied(null);
    }
  };

  return (
    <div className="card space-y-3">
      <div>
        <h2 className="text-lg font-medium">Following requests</h2>
        <p className="mt-1 text-sm text-zinc-400">
          {info && info.minutes > 0
            ? `Every ${info.minutes} minutes Requestarr asks each app how approved requests are doing. `
            : 'The regular check is off. '}
          A webhook from an app makes it check that app right away. The addresses below are secret: anyone with one
          can only start a check.
        </p>
      </div>
      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      {info && (
        <>
          <ul className="space-y-1 text-xs text-zinc-500">
            {Object.keys(info.hooks).map((name) => <li key={name}>{lastLine(name, info.last[name])}</li>)}
          </ul>
          <div className="flex flex-wrap gap-2">
            <button className="btn" disabled={busy} onClick={checkNow}>Check now</button>
            <button className="btn-quiet" onClick={newAddresses}>New webhook addresses</button>
          </div>
          {result && <p role="status" className="text-sm text-emerald-400">{result}</p>}
          <div className="space-y-3">
            {Object.entries(info.hooks).map(([name, path]) => {
              const url = `${window.location.origin}${path}`;
              return (
                <div key={name}>
                  <p className="text-xs text-zinc-400">{WHERE_HOOK[name]}</p>
                  <div className="mt-1 flex gap-2">
                    <input className="field min-w-0 flex-1 font-mono text-xs" readOnly value={url}
                      aria-label={`${APP_NAME[name]} webhook address`} onFocus={(e) => e.target.select()} />
                    <button className="btn-quiet" onClick={() => copy(name, url)}>
                      {copied === name ? 'Copied' : 'Copy'}
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
        </>
      )}
    </div>
  );
}

function LimitsForm() {
  const [days, setDays] = useState('7');
  const [defaults, setDefaults] = useState(null);
  const [error, setError] = useState(null);
  const [saved, setSaved] = useState(false);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api('/settings/limits')
      .then((p) => {
        setDays(String(p.days));
        setDefaults(Object.fromEntries(KINDS.map((k) => [k, fromLimit(p.defaults[k])])));
      })
      .catch((err) => setError(err.message));
  }, []);

  const save = async (e) => {
    e.preventDefault();
    setSaved(false);
    const values = Object.fromEntries(KINDS.map((k) => [k, toLimit(defaults[k])]));
    const span = Number(days);
    if (!Number.isInteger(span) || span < 1 || span > 365) {
      setError('The window is 1 to 365 days.');
      return;
    }
    if (Object.values(values).some((v) => Number.isNaN(v))) {
      setError('Limits are whole numbers, or blank for no limit.');
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const p = await api('/settings/limits', { method: 'PUT', body: { days: span, defaults: values } });
      setDays(String(p.days));
      setDefaults(Object.fromEntries(KINDS.map((k) => [k, fromLimit(p.defaults[k])])));
      setSaved(true);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={save} className="card space-y-4">
      <div>
        <h2 className="text-lg font-medium">Request limits</h2>
        <p className="mt-1 text-sm text-zinc-400">
          How many requests each person gets over a number of days, for example 10 movies every 7 days. Leave a
          box blank for no limit. You can give a profile its own limits on the Profiles page. Admins have no limit.
        </p>
      </div>
      {!defaults ? (
        <p className="text-sm text-zinc-400">{error || 'Loading…'}</p>
      ) : (
        <>
          <label className="flex items-center gap-3 text-sm">
            <span className="w-28">Every</span>
            <input className="field w-24" inputMode="numeric" aria-label="Days" value={days}
              onChange={(e) => setDays(e.target.value)} />
            <span>days</span>
          </label>
          {KINDS.map((k) => (
            <label key={k} className="flex items-center gap-3 text-sm">
              <span className="w-28">{KIND_LABEL[k]}</span>
              <input className="field w-24" inputMode="numeric" placeholder="No limit" aria-label={`${KIND_LABEL[k]} limit`}
                value={defaults[k]} onChange={(e) => setDefaults({ ...defaults, [k]: e.target.value })} />
            </label>
          ))}
          {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
          {saved && <p className="text-sm text-emerald-400">Saved.</p>}
          <button className="btn" disabled={busy}>Save</button>
        </>
      )}
    </form>
  );
}

// The free TMDB key behind Discover's Trending and Popular rows.
function TmdbCard() {
  const [keySet, setKeySet] = useState(null);
  const [editing, setEditing] = useState(false);
  const first = useFocusOnEdit(editing);
  const [key, setKey] = useState('');
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api('/settings/tmdb')
      .then((r) => setKeySet(r.key_set))
      .catch((err) => setError(err.message));
  }, []);

  const run = async (method, body) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const r = await api('/settings/tmdb', { method, body });
      setKeySet(r.key_set);
      setKey('');
      setEditing(false);
      setNotice(r.key_set ? 'Saved. Discover now shows Trending and Popular.' : 'Removed.');
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <form className="card flex flex-col gap-3" onSubmit={(e) => { e.preventDefault(); run('PUT', { key: key.trim() }); }}>
      <CardHead title="TMDB" badge={keySet && 'Key saved'}
        onEdit={keySet && !editing && (() => { setNotice(null); setEditing(true); })}>
        Discover's Trending and Popular rows come from TMDB. Get a free key at themoviedb.org (sign in, Settings,
        API) and paste either the API key or the read access token. Search works without it.
      </CardHead>
      <CardBody>
        {keySet && !editing ? (
          <SavedList rows={[['Key', HIDDEN]]} />
        ) : keySet !== null && (
          <>
            <input ref={first} className="field" type="password" autoComplete="off" aria-label="TMDB key"
              placeholder={keySet ? 'Key saved (paste a new one to change it)' : 'TMDB key'}
              value={key} onChange={(e) => setKey(e.target.value)} />
            <div className="flex flex-wrap gap-2">
              <button className="btn" disabled={busy || key.trim().length < 10}>Check and save</button>
              {keySet && (
                <>
                  <button type="button" className="btn-quiet" disabled={busy} onClick={() => run('DELETE')}>Remove</button>
                  <button type="button" className="btn-quiet" disabled={busy}
                    onClick={() => { setKey(''); setError(null); setEditing(false); }}>Cancel</button>
                </>
              )}
            </div>
          </>
        )}
        {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
        {notice && <p role="status" className="text-sm text-emerald-400">{notice}</p>}
      </CardBody>
    </form>
  );
}

// Keys for other apps, like The Vault, to ask for things for people here.
// Each request is still the person's own: their limits, approval and alerts.
function AppsCard() {
  const [keys, setKeys] = useState(null);
  const [name, setName] = useState('');
  const [made, setMade] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api('/settings/apps')
      .then(setKeys)
      .catch((err) => setError(err.message));
  }, []);

  const make = async () => {
    setBusy(true);
    setError(null);
    try {
      const r = await api('/settings/apps', { method: 'POST', body: { name: name.trim() } });
      const { key, ...shown } = r;
      setMade({ id: r.id, name: r.name, key });
      setKeys([...(keys || []), shown]);
      setName('');
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const remove = async (k) => {
    if (!window.confirm(`Remove the key for ${k.name}? It stops working with Requestarr until you give it a new one.`)) return;
    setBusy(true);
    setError(null);
    try {
      await api(`/settings/apps/${k.id}`, { method: 'DELETE' });
      setKeys(keys.filter((x) => x.id !== k.id));
      if (made && made.id === k.id) setMade(null);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <form className="card space-y-3" onSubmit={(e) => { e.preventDefault(); make(); }}>
      <div>
        <h2 className="text-lg font-medium">Apps</h2>
        <p className="mt-1 text-sm text-zinc-400">
          Let another app, like The Vault, ask for things for people here. It sends its key and the person's user
          name, and the request is that person's: their limits, approval and alerts. Make one key per app.
        </p>
      </div>
      {keys && keys.length > 0 && (
        <ul className="space-y-1 text-sm">
          {keys.map((k) => (
            <li key={k.id} className="flex items-center justify-between gap-2">
              <span>
                {k.name} <span className="text-zinc-500">{k.prefix}…</span>
                <span className="ml-2 text-xs text-zinc-500">
                  {k.last_used_at ? `last used ${new Date(k.last_used_at).toLocaleDateString()}` : 'not used yet'}
                </span>
              </span>
              <button type="button" className="btn-quiet" disabled={busy} onClick={() => remove(k)}
                aria-label={`Remove the key for ${k.name}`}>Remove</button>
            </li>
          ))}
        </ul>
      )}
      {made && (
        <div role="status" className="space-y-1 rounded-sm border border-amber-700 bg-amber-950/40 p-3 text-sm">
          <p>Copy this key into {made.name} now. It won't be shown again.</p>
          <code className="block select-all break-all text-amber-200">{made.key}</code>
        </div>
      )}
      <input className="field" aria-label="App name" placeholder="App name, like The Vault" maxLength={64}
        value={name} onChange={(e) => setName(e.target.value)} />
      <button className="btn" disabled={busy || !name.trim()}>Make a key</button>
      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
    </form>
  );
}

// Email for everyone's alerts. Pick a provider and its server fills in;
// "Other" takes any mail server. Each install uses its own mail account.
function EmailCard() {
  const [saved, setSaved] = useState(null);
  const [editing, setEditing] = useState(false);
  const first = useFocusOnEdit(editing);
  const [form, setForm] = useState(null);
  const [password, setPassword] = useState('');
  const [testTo, setTestTo] = useState('');
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);

  const show = (s) => {
    setSaved(s);
    setForm({
      smtp_provider: s.smtp_provider || '',
      public_url: s.public_url || '',
      smtp_host: s.smtp_host || '',
      smtp_port: String(s.smtp_port || 587),
      smtp_security: s.smtp_security || 'starttls',
      smtp_username: s.smtp_username || '',
      smtp_from: s.smtp_from || '',
      smtp_from_name: s.smtp_from_name || '',
    });
    setPassword('');
  };

  useEffect(() => {
    api('/settings/alerts')
      .then(show)
      .catch((err) => setError(err.message));
  }, []);

  const set = (name) => (e) => setForm({ ...form, [name]: e.target.value });

  const run = async (fn) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await fn();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const provider = saved?.providers.find((p) => p.id === form?.smtp_provider);
  const other = provider?.id === 'other';
  const askLogin = provider && provider.works !== false && (other || provider.username === null);

  const save = () => {
    const port = Number(form.smtp_port);
    if (other && (!Number.isInteger(port) || port < 1 || port > 65535)) {
      setError('The port is a number from 1 to 65535.');
      return;
    }
    run(async () => {
      const body = { ...form, smtp_port: other ? port : null, smtp_password: password || null };
      show(await api('/settings/alerts', { method: 'PUT', body }));
      setEditing(false);
      setNotice('Saved. Send a test email to check it.');
    });
  };

  const test = () =>
    run(async () => {
      await api('/settings/alerts/test', { method: 'POST', body: { to: testTo.trim() || null } });
      setNotice('Test email sent. Check that inbox (and its spam folder).');
    });

  const stop = () =>
    run(async () => {
      show(await api('/settings/alerts', { method: 'DELETE' }));
      setEditing(false);
      setNotice('Email is off. The mail account and its password are forgotten.');
    });

  const field = (name, label, props = {}) => (
    <label className="block text-sm">
      <span className="mb-1 block text-zinc-400">{label}</span>
      <input className="field" value={form[name]} onChange={set(name)} {...props} />
    </label>
  );

  return (
    <form className="card space-y-3" onSubmit={(e) => { e.preventDefault(); save(); }}>
      <CardHead title="Email" badge={saved?.email_ready && 'On'}
        onEdit={saved?.email_ready && !editing && (() => { setNotice(null); setEditing(true); })}>
        Everyone gets alerts on their Alerts page. To email them too, set up the account emails are sent from here;
        then each person adds their own address and picks their alerts on My account.
      </CardHead>
      {!form ? (
        <p className="text-sm text-zinc-400">{error || 'Loading…'}</p>
      ) : saved.email_ready && !editing ? (
        <>
          <SavedList
            rows={[
              ['Sends with', provider ? provider.name : saved.smtp_provider],
              other && ['Mail server', `${saved.smtp_host}:${saved.smtp_port}`],
              ['From', saved.smtp_from_name ? `${saved.smtp_from_name} <${saved.smtp_from}>` : saved.smtp_from],
              saved.smtp_username && ['Login', saved.smtp_username],
              ['Password', saved.smtp_password_set ? HIDDEN : 'None'],
              ['Links in emails', saved.public_url || 'Not set'],
            ]}
          />
          {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
          {notice && <p role="status" className="text-sm text-emerald-400">{notice}</p>}
          <div className="flex flex-wrap items-end gap-2 border-t border-zinc-800 pt-3">
            <label className="block flex-1 text-sm">
              <span className="mb-1 block text-zinc-400">Send a test to</span>
              <input className="field" type="email" aria-label="Test email address"
                placeholder="Your address (or leave empty to use My account's)"
                value={testTo} onChange={(e) => setTestTo(e.target.value)} />
            </label>
            <button type="button" className="btn-quiet" disabled={busy} onClick={test}>Send test email</button>
          </div>
        </>
      ) : (
        <>
          <label className="block text-sm">
            <span className="mb-1 block text-zinc-400">Send email with</span>
            <select ref={first} className="field" aria-label="Mail provider" value={form.smtp_provider} onChange={set('smtp_provider')}>
              <option value="">Pick one…</option>
              {saved.providers.map((p) => (
                <option key={p.id} value={p.id}>{p.name}</option>
              ))}
            </select>
          </label>
          {provider && (
            <p className="text-sm text-zinc-400">
              {provider.help}{' '}
              {provider.link && (
                <a href={provider.link} target="_blank" rel="noreferrer" className="text-amber-400 hover:underline">
                  {provider.name.replace(/ \(.*\)$/, '')}'s help page
                </a>
              )}
            </p>
          )}
          {provider && provider.works !== false && (
            <>
              {other && (
                <div className="grid gap-3 sm:grid-cols-3">
                  <div className="sm:col-span-2">{field('smtp_host', 'Mail server', { placeholder: 'smtp.example.com' })}</div>
                  {field('smtp_port', 'Port', { inputMode: 'numeric' })}
                  <label className="block text-sm sm:col-span-3">
                    <span className="mb-1 block text-zinc-400">Security</span>
                    <select className="field" aria-label="Mail security" value={form.smtp_security} onChange={set('smtp_security')}>
                      <option value="starttls">STARTTLS (usually port 587)</option>
                      <option value="ssl">SSL (usually port 465)</option>
                      <option value="none">None (a mail relay at home)</option>
                    </select>
                  </label>
                </div>
              )}
              <div className="grid gap-3 sm:grid-cols-2">
                {field('smtp_from', 'Send from this address', { type: 'email', autoComplete: 'off', placeholder: 'requests@example.com' })}
                {field('smtp_from_name', 'Name emails show', { placeholder: 'Requestarr' })}
              </div>
              {askLogin && field('smtp_username', other ? 'Mail user name (if it needs one)' : `SMTP login from ${provider.name.replace(/ \(.*\)$/, '')}`, { autoComplete: 'off' })}
              <label className="block text-sm">
                <span className="mb-1 block text-zinc-400">{provider.password}</span>
                <input className="field" type="password" autoComplete="new-password" aria-label="Mail password or key"
                  placeholder={saved.smtp_password_set ? 'Saved (paste a new one to change it)' : `Paste the ${provider.password.toLowerCase()}`}
                  value={password} onChange={(e) => setPassword(e.target.value)} />
              </label>
              {field('public_url', 'Requestarr address for links in emails', { placeholder: 'https://requests.example.com' })}
            </>
          )}
          {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
          {notice && <p role="status" className="text-sm text-emerald-400">{notice}</p>}
          <div className="flex flex-wrap gap-2">
            <button className="btn" disabled={busy || !provider || provider.works === false}>Save email</button>
            {saved.email_ready && (
              <>
                <button type="button" className="btn-quiet" disabled={busy} onClick={stop}>Stop sending email</button>
                <button type="button" className="btn-quiet" disabled={busy}
                  onClick={() => { show(saved); setError(null); setEditing(false); }}>Cancel</button>
              </>
            )}
          </div>
        </>
      )}
    </form>
  );
}

// Copy Ombi's users and open requests, through Ombi's API. Trial run first.
// How often the page asks how a trial run or copy is going.
const OMBI_POLL_MS = 1000;

function ombiProgress(job) {
  const what = job.dry_run ? 'Trial run' : 'Copying';
  const count = job.total ? ` (${job.done} of ${job.total})` : '';
  return `${what}: ${job.step}${count}… ${Math.round(job.seconds)} s so far`;
}

function OmbiCard() {
  const [saved, setSaved] = useState(null);
  const [editing, setEditing] = useState(false);
  const first = useFocusOnEdit(editing);
  const [url, setUrl] = useState('');
  const [key, setKey] = useState('');
  const [report, setReport] = useState(null);
  const [tried, setTried] = useState(false);
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);
  // A trial run or copy going on in the background, followed until it ends.
  const [job, setJob] = useState(null);
  const timer = useRef(null);
  // Each Ombi user and the profile they go to (from the last run), the
  // profiles here and the choices saved so far.
  const [people, setPeople] = useState(null);
  const [profiles, setProfiles] = useState([]);
  const [matches, setMatches] = useState({});

  const loadMatches = () =>
    api('/settings/ombi/matches')
      .then((r) => {
        setMatches(r.matches);
        setProfiles(r.profiles);
      })
      .catch(() => {});

  // Show a finished run's report; keep asking about one still going.
  const follow = (j, { quiet = false } = {}) => {
    if (!j) return;
    if (j.state === 'running') {
      setJob(j);
      timer.current = setTimeout(() => {
        api('/settings/ombi/import')
          .then((next) => {
            if (next && next.id === j.id) {
              follow(next);
              return;
            }
            setJob(null);
            setError('The run stopped because Requestarr restarted. Start it again.');
          })
          .catch((err) => {
            setJob(null);
            setError(err.message);
          });
      }, OMBI_POLL_MS);
      return;
    }
    setJob(null);
    if (j.state === 'failed') {
      setError(j.error);
      return;
    }
    setReport(j.result.lines);
    setTried(j.result.dry_run);
    setPeople(j.result.users || null);
    loadMatches();
    if (!j.result.dry_run && !quiet) setNotice('Copied.');
  };

  useEffect(() => {
    api('/settings/ombi')
      .then((s) => {
        setSaved(s);
        setUrl(s.url || '');
      })
      .catch((err) => setError(err.message));
    // A run started before this page opened (or before a reload).
    api('/settings/ombi/import')
      .then((j) => follow(j, { quiet: true }))
      .catch(() => {});
    return () => clearTimeout(timer.current);
  }, []);

  const run = async (fn) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await fn();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const connect = () =>
    run(async () => {
      const r = await api('/settings/ombi', { method: 'PUT', body: { url: url.trim(), api_key: key.trim() || null } });
      setSaved(r);
      setUrl(r.url || '');
      setKey('');
      setEditing(false);
      setNotice(`Connected. Ombi has ${r.users} ${r.users === 1 ? 'user' : 'users'}. Do a trial run next.`);
    });

  const forget = () =>
    run(async () => {
      const r = await api('/settings/ombi', { method: 'DELETE' });
      setSaved(r);
      setUrl('');
      setEditing(false);
      setReport(null);
      setPeople(null);
      setTried(false);
      setNotice("Ombi's address and key are forgotten.");
    });

  const copy = (dryRun) =>
    run(async () => {
      setReport(null);
      setPeople(null);
      const j = await api('/settings/ombi/import', { method: 'POST', body: { dry_run: dryRun } });
      follow(j);
    });

  // Send one Ombi user's requests to a profile already here (or 0: a new one).
  const pick = (person, profileId) =>
    run(async () => {
      const r = await api('/settings/ombi/matches', {
        method: 'PUT',
        body: { matches: { ...matches, [person.ombi_id]: profileId } },
      });
      setMatches(r.matches);
      setProfiles(r.profiles);
      const chosen = r.profiles.find((p) => p.id === profileId);
      setPeople((all) =>
        all.map((p) =>
          p.ombi_id === person.ombi_id
            ? { ...p, profile_id: profileId || null, profile_name: chosen ? chosen.username : p.profile_name,
                how: profileId ? 'your choice' : 'new' }
            : p,
        ),
      );
      setTried(false);
      setNotice('Saved. Do a trial run again to check it before copying.');
    });

  const copied = report && report[0] === 'Copied from Ombi.';
  const going = Boolean(job);

  return (
    <form className="card space-y-3" onSubmit={(e) => { e.preventDefault(); connect(); }}>
      <CardHead title="Import from Ombi" badge={saved?.api_key_set && 'Connected'}
        onEdit={saved?.api_key_set && !editing && !going && (() => { setNotice(null); setEditing(true); })}>
        Copies Ombi's users and their open movie and TV requests. Requestarr only reads from Ombi; nothing there
        changes. Connect Radarr and Sonarr and add the TMDB key first: Ombi keeps shows by their TMDB number.
      </CardHead>
      {!saved ? (
        <p className="text-sm text-zinc-400">{error || 'Loading…'}</p>
      ) : (
        <>
          {saved.api_key_set && !editing ? (
            <SavedList rows={[['Address', saved.url], ['API key', HIDDEN]]} />
          ) : (
          <div className="grid gap-3 sm:grid-cols-2">
            <label className="block text-sm">
              <span className="mb-1 block text-zinc-400">Ombi's address</span>
              <input ref={first} className="field" aria-label="Ombi address" placeholder="http://192.168.1.10:3579"
                value={url} onChange={(e) => setUrl(e.target.value)} />
            </label>
            <label className="block text-sm">
              <span className="mb-1 block text-zinc-400">Ombi's API key (Ombi: Settings, Ombi)</span>
              <input className="field" type="password" autoComplete="off" aria-label="Ombi API key"
                placeholder={saved.api_key_set ? 'Saved (paste a new one to change it)' : 'API key'}
                value={key} onChange={(e) => setKey(e.target.value)} />
            </label>
          </div>
          )}
          <div className="flex flex-wrap gap-2">
            {saved.api_key_set && !editing ? (
              <>
                <button type="button" className="btn" disabled={busy || going} onClick={() => copy(true)}>Trial run</button>
                <button type="button" className="btn" disabled={busy || going || !tried} onClick={() => copy(false)}
                  title={tried ? '' : 'Do a trial run first'}>
                  Copy now
                </button>
              </>
            ) : (
              <>
                <button className="btn-quiet" disabled={busy || going || !url.trim() || (!key.trim() && !saved.api_key_set)}>
                  Connect to Ombi
                </button>
                {saved.api_key_set && (
                  <>
                    <button type="button" className="btn-quiet" disabled={busy || going} onClick={forget}>Forget Ombi</button>
                    <button type="button" className="btn-quiet" disabled={busy}
                      onClick={() => { setUrl(saved.url || ''); setKey(''); setError(null); setEditing(false); }}>
                      Cancel
                    </button>
                  </>
                )}
              </>
            )}
          </div>
          {busy && !going && <p className="text-sm text-zinc-400">Working…</p>}
          {going && (
            <p aria-live="polite" aria-label="How the run is going" className="text-sm text-zinc-400">
              {ombiProgress(job)} A big Ombi can take a few minutes; you can leave this page and come back.
            </p>
          )}
          {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
          {notice && <p role="status" className="text-sm text-emerald-400">{notice}</p>}
          {report && (
            <pre aria-label="What the copy found" className="whitespace-pre-wrap rounded-sm bg-zinc-950 p-3 text-xs text-zinc-300">
              {report.join('\n')}
            </pre>
          )}
          {people && people.length > 0 && (
            <div aria-label="Who's who" className="space-y-2 rounded-sm bg-zinc-950 p-3">
              <h3 className="text-sm font-medium">Who's who</h3>
              <p className="text-xs text-zinc-400">
                Whose requests go where. If an Ombi user is someone who already has a profile here, pick it, then do a
                trial run again.
              </p>
              <ul className="space-y-1">
                {people.map((p) => (
                  <li key={p.ombi_id} className="flex flex-wrap items-center gap-2 text-sm">
                    <span>
                      {p.ombi_name}
                      {p.admin ? ' (Ombi admin)' : ''} →
                    </span>
                    <select className="field w-auto" aria-label={`Profile for ${p.ombi_name}`}
                      value={String(p.profile_id || 0)} disabled={busy || going}
                      onChange={(e) => pick(p, Number(e.target.value))}>
                      <option value="0">{p.how === 'new' ? `New profile: ${p.profile_name}` : 'A new profile'}</option>
                      {profiles.map((pr) => (
                        <option key={pr.id} value={String(pr.id)}>{pr.username} (already here)</option>
                      ))}
                    </select>
                  </li>
                ))}
              </ul>
            </div>
          )}
          {copied && (
            <p className="text-sm">
              Next: <Link to="/users" className="text-amber-400 hover:underline">set a first password</Link> for each copied
              profile and pass it on. They choose their own when they first sign in.
            </p>
          )}
        </>
      )}
    </form>
  );
}
