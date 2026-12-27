import { useEffect, useRef, useState } from 'react';
import { api } from '../api.js';
import ChangePassword from './ChangePassword.jsx';
import Avatar from '../components/Avatar.jsx';
import { PICTURES } from '../avatars.js';
import { KIND_LABEL, describeLimit } from '../kinds.js';

// How each test send went, without a doubled full stop.
const said = (v) => String(v).replace(/\.$/, '');

// Your own alerts: always on the Alerts page, and by email too if you turn
// it on, for the ones you pick.
function AlertChoices() {
  const [prefs, setPrefs] = useState(null);
  const [email, setEmail] = useState('');
  const [emailOn, setEmailOn] = useState(false);
  const [picked, setPicked] = useState([]);
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);

  const show = (p) => {
    setPrefs(p);
    setEmail(p.email || '');
    setEmailOn(p.email_alerts);
    setPicked(p.email_events);
  };

  useEffect(() => {
    api('/account/alerts')
      .then(show)
      .catch((err) => setError(err.message));
  }, []);

  const toggle = (event) => (e) =>
    setPicked(e.target.checked ? [...picked, event] : picked.filter((x) => x !== event));

  const save = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const body = { email: email.trim() || null, email_alerts: emailOn, email_events: picked };
      show(await api('/account/alerts', { method: 'PUT', body }));
      setNotice('Saved.');
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const test = async () => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const r = await api('/account/alerts/test', { method: 'POST' });
      const mail = r.email === 'off' ? 'not turned on' : r.email;
      setNotice(`Test sent. Alerts page: ${said(r.inbox)}. Email: ${said(mail)}.`);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={save} className="card max-w-lg space-y-3">
      <div>
        <h2 className="text-lg font-medium">My alerts</h2>
        <p className="mt-1 text-sm text-zinc-400">
          You always get alerts on the Alerts page: when a request is approved or declined, found, and ready, and when
          a problem you reported is answered. You can get the ones you pick by email too.
        </p>
      </div>
      {!prefs ? (
        <p className="text-sm text-zinc-400">{error || 'Loading…'}</p>
      ) : (
        <>
          <input className="field" type="email" autoComplete="email" aria-label="My email address"
            placeholder="Email address" value={email} onChange={(e) => setEmail(e.target.value)} />
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={emailOn} onChange={(e) => setEmailOn(e.target.checked)} />
            Email me my alerts
          </label>
          {emailOn && !prefs.email_ready && (
            <p className="text-xs text-zinc-500">An admin still has to set up email in Settings before any goes out.</p>
          )}
          {emailOn && (
            <fieldset className="space-y-1 rounded-sm border border-zinc-800 p-3">
              <legend className="px-1 text-sm text-zinc-400">Email me when</legend>
              {prefs.choices.map((c) => (
                <label key={c.event} className="flex items-center gap-2 text-sm">
                  <input type="checkbox" checked={picked.includes(c.event)} onChange={toggle(c.event)} />
                  {c.label}
                </label>
              ))}
            </fieldset>
          )}
          {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
          {notice && <p role="status" className="text-sm text-emerald-400">{notice}</p>}
          <div className="flex flex-wrap gap-2">
            <button className="btn" disabled={busy}>Save</button>
            <button type="button" className="btn-quiet" disabled={busy} onClick={test}>Send me a test</button>
          </div>
        </>
      )}
    </form>
  );
}

// Your profile picture: one of the built-in pictures, or your own photo
// (the server crops it square, shrinks it and drops anything hidden in it).
function ProfilePicture({ user, onChanged }) {
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const fileInput = useRef(null);
  const avatar = user?.avatar || null;

  const save = async (call) => {
    setBusy(true);
    setError(null);
    try {
      await call();
      await onChanged();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };
  const pick = (name) => save(() => api('/account/picture', { method: 'PUT', body: { picture: name } }));
  const upload = (e) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file) return;
    if (file.size > 10 * 1024 * 1024) {
      setError('That picture is too big. Use one under 10 MB.');
      return;
    }
    save(() => api('/account/photo', { method: 'POST', file }));
  };

  return (
    <div className="card max-w-xl space-y-4">
      <h2 className="text-lg font-medium">Profile picture</h2>
      <div className="flex items-center gap-4">
        <Avatar avatar={avatar} size={72} label="Your profile picture" />
        <div className="flex flex-wrap gap-2">
          <button type="button" className="btn" disabled={busy} onClick={() => fileInput.current?.click()}>
            Upload a photo
          </button>
          {avatar && (
            <button type="button" className="btn-quiet" disabled={busy} onClick={() => pick(null)}>
              Remove picture
            </button>
          )}
          <input
            ref={fileInput}
            type="file"
            accept="image/jpeg,image/png,image/webp"
            className="hidden"
            aria-label="Photo to upload"
            onChange={upload}
          />
        </div>
      </div>
      <p className="text-sm text-zinc-400">Or pick one of these:</p>
      <div className="grid grid-cols-6 gap-2 sm:grid-cols-12">
        {PICTURES.map((pic) => {
          const on = avatar?.picture === pic.name;
          return (
            <button
              key={pic.name}
              type="button"
              aria-label={pic.label}
              aria-pressed={on}
              disabled={busy}
              onClick={() => pick(pic.name)}
              className={`flex aspect-square min-h-11 items-center justify-center rounded-full text-2xl ring-offset-2 ring-offset-zinc-900 ${on ? 'ring-2 ring-amber-400' : 'hover:ring-2 hover:ring-zinc-500'}`}
              style={{ backgroundColor: pic.color }}
            >
              <span aria-hidden="true">{pic.emoji}</span>
            </button>
          );
        })}
      </div>
      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
    </div>
  );
}

// Delete your own profile, after typing your password.
function DeleteProfile({ onDeleted }) {
  const [open, setOpen] = useState(false);
  const [password, setPassword] = useState('');
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  const remove = async (e) => {
    e.preventDefault();
    if (!window.confirm("Delete your profile for good? This can't be undone.")) return;
    setBusy(true);
    setError(null);
    try {
      await api('/account/delete', { method: 'POST', body: { password } });
      onDeleted();
    } catch (err) {
      setError(err.message);
      setBusy(false);
    }
  };

  return (
    <div className="card max-w-lg space-y-3">
      <h2 className="text-lg font-medium">Delete my profile</h2>
      <p className="text-sm text-zinc-400">
        Your profile, alerts and alert settings are deleted at once. Your past requests stay for the admins, without your
        name. See <a href="/privacy" className="text-amber-400 hover:underline">Privacy</a>.
      </p>
      {!open ? (
        <button className="btn-quiet" onClick={() => setOpen(true)}>Delete my profile…</button>
      ) : (
        <form onSubmit={remove} className="space-y-3">
          <input className="field" type="password" autoComplete="current-password" aria-label="Password to delete my profile"
            placeholder="Your password" value={password} onChange={(e) => setPassword(e.target.value)} />
          {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
          <div className="flex gap-2">
            <button className="btn bg-red-600 hover:bg-red-500" disabled={busy || !password}>Delete for good</button>
            <button type="button" className="btn-quiet" onClick={() => setOpen(false)}>Keep it</button>
          </div>
        </form>
      )}
    </div>
  );
}

// What's left of each request limit (it used to be on the first page).
function MyLimits() {
  const [limits, setLimits] = useState(null);
  useEffect(() => {
    let live = true;
    api('/requests/limits')
      .then((rows) => live && setLimits(rows))
      .catch(() => live && setLimits(null));
    return () => {
      live = false;
    };
  }, []);
  if (!limits || limits.length === 0) return null;
  return (
    <div className="card max-w-xl">
      <h2 className="mb-3 text-lg font-medium">My request limits</h2>
      <ul className="space-y-1 text-sm">
        {limits.map((row) => (
          <li key={row.kind} className="flex justify-between gap-4">
            <span className="text-zinc-300">{KIND_LABEL[row.kind]}</span>
            <span className="text-right text-zinc-400">{describeLimit(row)}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

export default function Account({ user, onChanged, onPasswordChanged, onDeleted }) {
  return (
    <div className="grid items-start gap-6 xl:grid-cols-2">
      <ProfilePicture user={user} onChanged={onChanged} />
      <MyLimits />
      <div className="card max-w-sm">
        <h2 className="mb-4 text-lg font-medium">Change my password</h2>
        <ChangePassword onDone={onPasswordChanged} />
      </div>
      <AlertChoices />
      <DeleteProfile onDeleted={onDeleted} />
    </div>
  );
}
