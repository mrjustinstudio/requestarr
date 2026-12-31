import { useCallback, useEffect, useRef, useState } from 'react';
import { useLocation } from 'react-router';
import Download from 'lucide-react/icons/download';
import { api } from '../api.js';
import ChangePassword from './ChangePassword.jsx';
import Avatar from '../components/Avatar.jsx';
import FormatChoice from '../components/FormatChoice.jsx';
import { THEME_CHOICES, THEME_EVENT, THEME_KEY, setThemeChoice, themeChoice } from '../theme.js';
import { PICTURES } from '../avatars.js';
import { KIND_LABEL, describeLimit, kindsShown } from '../kinds.js';
import { useReadyKinds } from '../setUp.js';
import { TMDB_NOTICE, TmdbLogo } from '../components/TmdbCredit.jsx';
import { startPlex, usePlexReturn } from '../plexSignIn.js';
import { withBase } from '../base.js';
import { byName, languageName, regionName } from '../place.js';
import { browserCanAlert, browserIsOn, turnOffBrowser, turnOnBrowser } from '../webPush.js';
import { N, currentLanguage, t, tp } from '../i18n.js';
import { dateTimeText } from '../dates.js';
import { useConfirm } from '../confirm.js';
import { LoadingLines } from '../components/PageStates.jsx';
import SignIns from './SignIns.jsx';

// How each test send went, without a doubled full stop.
const said = (v) => String(v).replace(/\.$/, '');

// Your own alerts: always on the Alerts page, and by email, on your phone
// or in this browser too if you turn them on, for the ones you pick.
function AlertChoices({ onLoaded }) {
  const [prefs, setPrefs] = useState(null);
  const [email, setEmail] = useState('');
  const [emailOn, setEmailOn] = useState(false);
  const [picked, setPicked] = useState([]);
  const [pushPicked, setPushPicked] = useState([]);
  const [browserOn, setBrowserOn] = useState(false);
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);
  const canAlert = browserCanAlert();

  const show = (p) => {
    setPrefs(p);
    setEmail(p.email || '');
    setEmailOn(p.email_alerts);
    setPicked(p.email_events);
    setPushPicked(p.push_events || []);
  };

  useEffect(() => {
    api('/account/alerts')
      .then(show)
      .catch((err) => setError(err.message))
      .finally(() => onLoaded?.('alerts'));
    if (canAlert) browserIsOn().then(setBrowserOn).catch(() => setBrowserOn(false));
  }, [canAlert, onLoaded]);

  const toggle = (event) => (e) =>
    setPicked(e.target.checked ? [...picked, event] : picked.filter((x) => x !== event));
  const togglePush = (event) => (e) =>
    setPushPicked(e.target.checked ? [...pushPicked, event] : pushPicked.filter((x) => x !== event));

  const browser = async (on) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const p = on ? await turnOnBrowser() : await turnOffBrowser();
      setPrefs(p);
      setBrowserOn(on);
      setNotice(on ? t('Alerts will show in this browser.') : t('This browser gets no more alerts.'));
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const save = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const body = { email: email.trim() || null, email_alerts: emailOn, email_events: picked, push_events: pushPicked };
      show(await api('/account/alerts', { method: 'PUT', body }));
      setNotice(t('Saved.'));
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
      const off = (v) => (v === 'off' || !v ? t('not turned on') : v);
      setNotice(
        t('Test sent. Alerts page: {inbox}. Email: {email}. Phone: {phone}. Browser: {browser}.', {
          inbox: said(r.inbox),
          email: said(off(r.email)),
          phone: said(off(r.push)),
          browser: said(off(r.browser)),
        }),
      );
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={save} className="card max-w-lg space-y-3">
      <div>
        <h2 className="text-lg font-medium">{t('My alerts')}</h2>
        <p className="mt-1 text-sm text-zinc-400">
          {t('You always get alerts on the Alerts page: when a request is approved or declined, found, and ready, and when a problem you reported is answered. You can get the ones you pick by email, on your phone and in this browser too.')}
        </p>
      </div>
      {!prefs ? (
        error ? <p role="alert" className="text-sm text-red-400">{error}</p> : <LoadingLines />
      ) : (
        <>
          <input className="field" type="email" autoComplete="email" aria-label={t('My email address')}
            placeholder={t('Email address')} value={email} onChange={(e) => setEmail(e.target.value)} />
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={emailOn} onChange={(e) => setEmailOn(e.target.checked)} />
            {t('Email me my alerts')}
          </label>
          {emailOn && !prefs.email_ready && (
            <p className="text-xs text-zinc-500">{t('An admin still has to set up email in Settings before any goes out.')}</p>
          )}
          {emailOn && (
            <fieldset className="space-y-1 rounded-sm border border-zinc-800 p-3">
              <legend className="px-1 text-sm text-zinc-400">{t('Email me when')}</legend>
              {prefs.choices.map((c) => (
                <label key={c.event} className="flex items-center gap-2 text-sm">
                  <input type="checkbox" checked={picked.includes(c.event)} onChange={toggle(c.event)} />
                  {c.label}
                </label>
              ))}
            </fieldset>
          )}
          <div className="space-y-2 border-t border-zinc-800 pt-3">
            <p className="text-sm">{t('Alerts in this browser')}</p>
            {!canAlert ? (
              <p className="text-xs text-zinc-500">
                {typeof window !== 'undefined' && !window.isSecureContext
                  ? t("This browser can't show Requestarr's alerts: it needs Requestarr's https:// address.")
                  : t("This browser can't show Requestarr's alerts. On an iPhone or iPad, add Requestarr to the Home Screen first, then open it from there.")}
              </p>
            ) : (
              <button type="button" className="btn-quiet" disabled={busy} onClick={() => browser(!browserOn)}>
                {browserOn ? t('Turn off alerts in this browser') : t('Turn on alerts in this browser')}
              </button>
            )}
            {(prefs.browsers > 0 || prefs.push_devices > 0) && (
              <>
                <p className="text-xs text-zinc-500">
                  {t('{devices} get your alerts.', {
                    devices: [
                      prefs.push_devices > 0 && tp(prefs.push_devices, '{n} phone', '{n} phones'),
                      prefs.browsers > 0 && tp(prefs.browsers, '{n} browser', '{n} browsers'),
                    ]
                      .filter(Boolean)
                      .reduce((a, b) => t('{a} and {b}', { a, b })),
                  })}
                </p>
                <fieldset className="space-y-1 rounded-sm border border-zinc-800 p-3">
                  <legend className="px-1 text-sm text-zinc-400">{t('On my phone and in browsers, tell me when')}</legend>
                  {prefs.choices.map((c) => (
                    <label key={c.event} className="flex items-center gap-2 text-sm">
                      <input type="checkbox" checked={pushPicked.includes(c.event)} onChange={togglePush(c.event)} />
                      {c.label}
                    </label>
                  ))}
                </fieldset>
              </>
            )}
          </div>
          {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
          {notice && <p role="status" className="text-sm text-emerald-400">{notice}</p>}
          <div className="flex flex-wrap gap-2">
            <button className="btn" disabled={busy}>{t('Save')}</button>
            <button type="button" className="btn-quiet" disabled={busy} onClick={test}>{t('Send me a test')}</button>
          </div>
        </>
      )}
    </form>
  );
}

// The language TMDB's titles and descriptions come in, and the country
// Discover's Popular rows and Where to watch follow; empty follows the
// server's (Settings, TMDB).
function LanguageAndCountry({ onChanged, onLoaded }) {
  const [data, setData] = useState(null);
  const [language, setLanguage] = useState('');
  const [region, setRegion] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    api('/account/place')
      .then((d) => {
        setData(d);
        setLanguage(d.language || '');
        setRegion(d.region || '');
      })
      .catch(() => {})
      .finally(() => onLoaded?.('place'));
  }, [onLoaded]);

  if (!data) return null;
  const save = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    setSaved(false);
    try {
      await api('/account/place', { method: 'PUT', body: { language: language || null, region: region || null } });
      setSaved(true);
      // The website's own words follow too, where they're translated.
      onChanged?.();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <form className="card max-w-lg space-y-3" onSubmit={save} aria-labelledby="place-head">
      <div>
        <h2 id="place-head" className="text-lg font-medium">{t('Language and country')}</h2>
        <p className="mt-1 text-sm text-zinc-400">
          {t("The website's words come in your language where they're translated, and titles, descriptions and people's bios from TMDB do when TMDB has them. Popular rows and Where to watch follow your country.")}
        </p>
      </div>
      <label className="block text-sm">
        {t('Language')}
        <select className="field mt-1" value={language} onChange={(e) => { setLanguage(e.target.value); setSaved(false); }}>
          <option value="">{t("The server's: {name}", { name: languageName(data.server.language) })}</option>
          {byName(data.languages, languageName).map((code) => (
            <option key={code} value={code}>{languageName(code)}</option>
          ))}
        </select>
      </label>
      <label className="block text-sm">
        {t('Country')}
        <select className="field mt-1" value={region} onChange={(e) => { setRegion(e.target.value); setSaved(false); }}>
          <option value="">{t("The server's: {name}", { name: regionName(data.server.region) })}</option>
          {byName(data.regions, regionName).map((code) => (
            <option key={code} value={code}>{regionName(code)}</option>
          ))}
        </select>
      </label>
      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      {saved && <p role="status" className="text-sm text-emerald-400">{t('Saved. Pages you open now follow it.')}</p>}
      <button className="btn" disabled={busy}>{t('Save')}</button>
    </form>
  );
}

// Your own alert apps: Telegram (through the server's bot), Pushover,
// Pushbullet, an ntfy topic, or a mention in the server's Discord. The
// address and secret words are shown with t(); the placeholders are
// examples.
const CHANNEL_FIELDS = {
  telegram: { address: N('Your Telegram ID'), placeholder: '123456789' },
  pushover: { address: N('Your user key'), placeholder: 'uQiRzpo4DXghDmr9QzzfQu27cmVRsG', secret: N('Your application token') },
  pushbullet: { secret: N('Access token') },
  ntfy: { address: N('Topic'), placeholder: 'sam-requests-7f3k', secret: N('Access token (optional)') },
  discord: { address: N('Your Discord user ID'), placeholder: '123456789012345678' },
};

function OwnChannels({ onLoaded }) {
  const ask = useConfirm();
  const [data, setData] = useState(null);
  const [form, setForm] = useState(null);
  const [error, setError] = useState(null);
  const [notes, setNotes] = useState({});
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api('/account/alerts')
      .then((d) => setData({ ...d, channels: d.channels || [], channel_kinds: d.channel_kinds || [] }))
      .catch(() => {})
      .finally(() => onLoaded?.('channels'));
  }, [onLoaded]);

  if (!data || (data.channel_kinds.length === 0 && data.channels.length === 0)) return null;
  const kinds = data.channel_kinds;
  const put = (c) =>
    setData((d) => ({
      ...d,
      channels: d.channels.some((x) => x.id === c.id) ? d.channels.map((x) => (x.id === c.id ? c : x)) : [...d.channels, c],
    }));
  const run = async (fn) => {
    setBusy(true);
    setError(null);
    try {
      await fn();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };
  const start = () =>
    setForm({ kind: kinds[0].kind, url: '', secret: '', events: data.choices.map((c) => c.event) });
  const save = (e) => {
    e.preventDefault();
    run(async () => {
      const body = { kind: form.kind, url: form.url.trim(), events: form.events };
      if (form.secret.trim()) body.secret = form.secret.trim();
      put(await api('/account/channels', { method: 'POST', body }));
      setForm(null);
    });
  };
  const test = (c) =>
    run(async () => {
      const r = await api(`/account/channels/${c.id}/test`, { method: 'POST' });
      put(r.channel);
      setNotes((n) => ({ ...n, [c.id]: r }));
    });
  const remove = async (c) => {
    if (!(await ask({ title: t('Remove {name}?', { name: c.name }), body: t('It stops getting your alerts.'), confirm: t('Remove') }))) return;
    run(async () => {
      await api(`/account/channels/${c.id}`, { method: 'DELETE' });
      setData((d) => ({ ...d, channels: d.channels.filter((x) => x.id !== c.id) }));
    });
  };
  const kind = form && kinds.find((k) => k.kind === form.kind);
  const fields = form ? CHANNEL_FIELDS[form.kind] || {} : {};
  const needsSecret = form && (form.kind === 'pushbullet' || (form.kind === 'pushover' && kind?.own_token === 'needed'));
  const ok = form && form.events.length > 0 && (!fields.address || form.url.trim()) && (!needsSecret || form.secret.trim());
  const tick = (event) => (e) =>
    setForm({ ...form, events: e.target.checked ? [...form.events, event] : form.events.filter((x) => x !== event) });

  return (
    <section className="card max-w-lg space-y-3" aria-labelledby="channels-head">
      <div>
        <h2 id="channels-head" className="text-lg font-medium">{t('My alert apps')}</h2>
        <p className="mt-1 text-sm text-zinc-400">
          {t("Get your own alerts in Telegram, Pushover, Pushbullet or ntfy, or be mentioned in the server's Discord. Only you see these.")}
        </p>
      </div>
      {data.channels.length > 0 && (
        <ul aria-label={t('My alert apps')} className="divide-y divide-zinc-800 border-y border-zinc-800 text-sm">
          {data.channels.map((c) => (
            <li key={c.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2">
              <div className="mr-auto min-w-0">
                <p>
                  {c.name} <span className="text-xs text-zinc-400">· {c.url_hint}{!c.enabled && ` · ${t('turned off')}`}</span>
                </p>
                {c.last_sent_at && (
                  <p className="text-xs text-zinc-400">
                    {t('Last sent {when} {result}', {
                      when: dateTimeText(c.last_sent_at),
                      result: c.last_ok
                        ? <span className="text-emerald-400">{t('worked')}</span>
                        : <span className="text-red-400">{t('failed: {error}', { error: c.last_error })}</span>,
                    })}
                  </p>
                )}
                {notes[c.id] && (
                  <p role="status" className={`text-xs ${notes[c.id].ok ? 'text-emerald-400' : 'text-red-400'}`}>{notes[c.id].detail}</p>
                )}
              </div>
              <div className="flex flex-wrap gap-1">
                {c.kind !== 'discord' && (
                  <button type="button" className="btn-quiet" disabled={busy} onClick={() => test(c)}
                    aria-label={t('Send {name} a test', { name: c.name })}>{t('Test')}</button>
                )}
                <button type="button" className="btn-quiet" disabled={busy}
                  onClick={() => run(async () => put(await api(`/account/channels/${c.id}`, { method: 'PATCH', body: { enabled: !c.enabled } })))}
                  aria-label={c.enabled ? t('Turn off {name}', { name: c.name }) : t('Turn on {name}', { name: c.name })}>{c.enabled ? t('Turn off') : t('Turn on')}</button>
                <button type="button" className="btn-quiet" disabled={busy} onClick={() => remove(c)}
                  aria-label={t('Remove {name}', { name: c.name })}>{t('Remove')}</button>
              </div>
            </li>
          ))}
        </ul>
      )}
      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      {!form && kinds.length > 0 && (
        <button type="button" className="btn-quiet" onClick={start}>{t('Add an alert app')}</button>
      )}
      {form && (
        <form onSubmit={save} aria-label={t('Add an alert app')} className="space-y-3">
          <label className="block text-sm">
            {t('App')}
            <select className="field mt-1" value={form.kind}
              onChange={(e) => setForm({ ...form, kind: e.target.value, url: '', secret: '' })}>
              {kinds.map((k) => <option key={k.kind} value={k.kind}>{k.label}</option>)}
            </select>
          </label>
          <p className="text-xs text-zinc-400">{kind?.help}</p>
          {fields.address && (
            <label className="block text-sm">
              {t(fields.address)}
              {form.kind === 'ntfy' && <span className="text-xs text-zinc-400"> {t('(on {server})', { server: kind?.server })}</span>}
              <input className="field mt-1 font-mono text-xs" autoComplete="off" maxLength={300}
                placeholder={fields.placeholder} value={form.url} onChange={(e) => setForm({ ...form, url: e.target.value })} />
            </label>
          )}
          {fields.secret && (
            <label className="block text-sm">
              {t(fields.secret)}
              {form.kind === 'pushover' && kind?.own_token === 'optional' && ` ${t('(optional: the server has one)')}`}
              <input className="field mt-1 font-mono text-xs" type="password" autoComplete="off" maxLength={200}
                value={form.secret} onChange={(e) => setForm({ ...form, secret: e.target.value })} />
            </label>
          )}
          <fieldset className="space-y-1 rounded-sm border border-zinc-800 p-3">
            <legend className="px-1 text-sm text-zinc-400">{t('Tell me when')}</legend>
            {data.choices.map((c) => (
              <label key={c.event} className="flex items-center gap-2 text-sm">
                <input type="checkbox" checked={form.events.includes(c.event)} onChange={tick(c.event)} />
                {c.label}
              </label>
            ))}
          </fieldset>
          <div className="flex flex-wrap gap-2">
            <button className="btn" disabled={busy || !ok}>{t('Save')}</button>
            <button type="button" className="btn-quiet" onClick={() => setForm(null)}>{t('Cancel')}</button>
          </div>
        </form>
      )}
    </section>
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
      setError(t('That picture is too big. Use one under 10 MB.'));
      return;
    }
    save(() => api('/account/photo', { method: 'POST', file }));
  };

  return (
    <div className="card max-w-xl space-y-4">
      <h2 className="text-lg font-medium">{t('Profile picture')}</h2>
      <div className="flex items-center gap-4">
        <Avatar avatar={avatar} size={72} label={t('Your profile picture')} />
        <div className="flex flex-wrap gap-2">
          <button type="button" className="btn" disabled={busy} onClick={() => fileInput.current?.click()}>
            {t('Upload a photo')}
          </button>
          {avatar && (
            <button type="button" className="btn-quiet" disabled={busy} onClick={() => pick(null)}>
              {t('Remove picture')}
            </button>
          )}
          <input
            ref={fileInput}
            type="file"
            accept="image/jpeg,image/png,image/webp"
            className="hidden"
            aria-label={t('Photo to upload')}
            onChange={upload}
          />
        </div>
      </div>
      <p className="text-sm text-zinc-400">{t('Or pick one of these:')}</p>
      <div className="grid grid-cols-6 gap-2 sm:grid-cols-12">
        {PICTURES.map((pic) => {
          const on = avatar?.picture === pic.name;
          return (
            <button
              key={pic.name}
              type="button"
              aria-label={t(pic.label)}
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

// Plex, Jellyfin and Emby accounts that sign in to this profile: link one
// (Plex on plex.tv's page; Jellyfin and Emby by signing in to them once) or
// unlink it. Hidden when the server has none set up and none is linked.
function MediaAccounts({ user, onLoaded }) {
  const [mine, setMine] = useState(null);
  const [linking, setLinking] = useState(null);
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);
  const onPlex = useCallback((r) => {
    setMine((m) => ({ ...(m || { available: [] }), links: r.linked }));
    setNotice(t('Your {service} account is linked.', { service: 'Plex' }));
  }, []);
  const plex = usePlexReturn('link', onPlex);

  useEffect(() => {
    api('/account/media')
      .then(setMine)
      .catch((err) => setError(err.message))
      .finally(() => onLoaded?.('media'));
  }, [onLoaded]);

  if (!mine) return error ? <p role="alert" className="text-sm text-red-400">{error}</p> : null;
  if (!mine.links.length && !mine.available.length) return null;
  const linked = new Set(mine.links.map((l) => l.kind));
  const free = mine.available.filter((a) => !linked.has(a.kind));
  const linkingName = free.find((a) => a.kind === linking)?.name;

  const run = async (work, done) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    plex.setError(null);
    try {
      setMine(await work());
      setNotice(done);
      return true;
    } catch (err) {
      setError(err.message);
      return false;
    } finally {
      setBusy(false);
    }
  };

  const unlink = (l) =>
    run(() => api(`/account/media/${l.kind}`, { method: 'DELETE' }), t('Your {service} account is unlinked.', { service: l.service }));

  const linkServer = async (e) => {
    e.preventDefault();
    const ok = await run(
      () => api(`/account/media/${linking}`, { method: 'POST', body: { username, password } }),
      t('Your {service} account is linked.', { service: linkingName }),
    );
    setPassword('');
    if (ok) {
      setUsername('');
      setLinking(null);
    }
  };

  const linkPlex = async () => {
    setBusy(true);
    setError(null);
    try {
      await startPlex('link');
    } catch (err) {
      setError(err.message);
      setBusy(false);
    }
  };

  return (
    <section aria-labelledby="media-title" className="card max-w-lg space-y-3">
      <div>
        <h2 id="media-title" className="text-lg font-medium">{t('Sign-in accounts')}</h2>
        <p className="mt-1 text-sm text-zinc-400">{t('Sign in with these instead of a Requestarr password.')}</p>
      </div>
      {plex.waiting && (
        <div role="status" className="flex items-center gap-3 text-sm text-zinc-400">
          {t('Finishing your Plex link…')}
          <button type="button" className="btn-quiet" onClick={plex.cancel}>{t('Cancel')}</button>
        </div>
      )}
      {mine.links.length > 0 && (
        <ul className="divide-y divide-zinc-800" aria-label={t('Linked accounts')}>
          {mine.links.map((l) => (
            <li key={l.kind} className="flex items-center justify-between gap-3 py-2 text-sm">
              <span>
                {l.service}: <span className="font-medium text-zinc-100">{l.name}</span>
              </span>
              <button type="button" className="btn-quiet" disabled={busy} aria-label={t('Unlink {service}', { service: l.service })}
                onClick={() => unlink(l)}>
                {t('Unlink')}
              </button>
            </li>
          ))}
        </ul>
      )}
      {!user.has_password && (
        <p className="text-xs text-zinc-500">
          {t('You have no Requestarr password. Choose one before you unlink your last account.')}
        </p>
      )}
      {free.length > 0 && !linking && (
        <div className="flex flex-wrap gap-2">
          {free.map((a) => (
            <button key={a.kind} type="button" className="btn-quiet" disabled={busy || plex.waiting}
              onClick={() => (a.kind === 'plex' ? linkPlex() : setLinking(a.kind))}>
              {t('Link {name}', { name: a.name })}
            </button>
          ))}
        </div>
      )}
      {linking && (
        <form onSubmit={linkServer} className="space-y-3">
          <input className="field" aria-label={t('{name} user name', { name: linkingName })} placeholder={t('{name} user name', { name: linkingName })}
            autoComplete="off" value={username} onChange={(e) => setUsername(e.target.value)} />
          <input className="field" type="password" aria-label={t('{name} password', { name: linkingName })}
            placeholder={t('{name} password', { name: linkingName })} autoComplete="off" value={password}
            onChange={(e) => setPassword(e.target.value)} />
          <p className="text-xs text-zinc-500">
            {t('Requestarr signs in to {name} once to check it’s you, and doesn’t keep the password.', { name: linkingName })}
          </p>
          <div className="flex gap-2">
            <button className="btn" disabled={busy || !username}>{t('Link')}</button>
            <button type="button" className="btn-quiet" onClick={() => setLinking(null)}>{t('Cancel')}</button>
          </div>
        </form>
      )}
      {(error || plex.error) && <p role="alert" className="text-sm text-red-400">{error || plex.error}</p>}
      {notice && <p className="text-sm text-emerald-400">{notice}</p>}
    </section>
  );
}

// Everything Requestarr keeps about you, as one file (STUDIO-GAPS.md, gap 8).
function MyData() {
  return (
    <section aria-labelledby="my-data-title" className="card max-w-lg space-y-3">
      <h2 id="my-data-title" className="text-lg font-medium">{t('My data')}</h2>
      <p className="text-sm text-zinc-400">
        {t('One file with everything Requestarr keeps about you: your account, requests, problem reports, alerts, searches and watch history. Passwords, keys and other people\'s names are never in it.')}
      </p>
      <a className="btn-quiet inline-flex items-center gap-2" href={withBase('/api/account/export')} download>
        <Download size={18} aria-hidden="true" />
        {t('Export my data')}
      </a>
    </section>
  );
}

// Delete your own profile, after typing your password (if it has one).
function DeleteProfile({ onDeleted, hasPassword = true }) {
  const ask = useConfirm();
  const [open, setOpen] = useState(false);
  const [password, setPassword] = useState('');
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  const remove = async (e) => {
    e.preventDefault();
    if (!(await ask({ title: t('Delete your account?'), body: t("This can't be undone."), confirm: t('Delete my account') }))) return;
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
      <h2 className="text-lg font-medium">{t('Delete my account')}</h2>
      <p className="text-sm text-zinc-400">
        {t('Your account, alerts and alert settings are deleted at once. Your past requests stay for the admins, without your name. Export your data first if you want a copy. See {privacy}.', {
          privacy: <a href={withBase(`/privacy?lang=${currentLanguage()}`)} className="text-amber-400 underline">{t('Privacy')}</a>,
        })}
      </p>
      {!open ? (
        <button className="btn-quiet" onClick={() => setOpen(true)}>{t('Delete my account…')}</button>
      ) : (
        <form onSubmit={remove} className="space-y-3">
          {hasPassword && (
            <input className="field" type="password" autoComplete="current-password" aria-label={t('Password to delete my account')}
              placeholder={t('Your password')} value={password} onChange={(e) => setPassword(e.target.value)} />
          )}
          {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
          <div className="flex gap-2">
            <button className="btn bg-red-700 text-white hover:bg-red-600" disabled={busy || (hasPassword && !password)}>
              {t('Delete for good')}
            </button>
            <button type="button" className="btn-quiet" onClick={() => setOpen(false)}>{t('Keep it')}</button>
          </div>
        </form>
      )}
    </div>
  );
}

// What's left of each request limit (it used to be on the first page).
function MyLimits({ onLoaded }) {
  const [limits, setLimits] = useState(null);
  const shown = kindsShown(useReadyKinds());
  useEffect(() => {
    let live = true;
    api('/requests/limits')
      .then((rows) => live && setLimits(rows))
      .catch(() => live && setLimits(null))
      .finally(() => onLoaded?.('limits'));
    return () => {
      live = false;
    };
  }, [onLoaded]);
  if (!limits || limits.length === 0) return null;
  return (
    <div className="card max-w-xl">
      <h2 className="mb-3 text-lg font-medium">{t('My request limits')}</h2>
      <ul className="space-y-1 text-sm">
        {limits.filter((row) => shown.includes(row.kind)).map((row) => (
          <li key={row.kind} className="flex justify-between gap-4">
            <span className="text-zinc-300">{KIND_LABEL[row.kind]}</span>
            <span className="text-right text-zinc-400">{describeLimit(row)}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

// Light or dark, for this browser only: System follows the device.
function Appearance() {
  const [choice, setChoice] = useState(themeChoice);
  // The account menu (or another tab) can change it while this page is open.
  useEffect(() => {
    const update = () => setChoice(themeChoice());
    const onStorage = (e) => {
      if (e.key === THEME_KEY || e.key === null) update();
    };
    window.addEventListener(THEME_EVENT, update);
    window.addEventListener('storage', onStorage);
    return () => {
      window.removeEventListener(THEME_EVENT, update);
      window.removeEventListener('storage', onStorage);
    };
  }, []);
  const pick = (v) => {
    setThemeChoice(v);
    setChoice(v);
  };
  return (
    <div className="card max-w-xl space-y-3">
      <h2 className="text-lg font-medium">{t('Appearance')}</h2>
      <FormatChoice value={choice} onChange={pick} label={t('Appearance')}
        choices={THEME_CHOICES} />
      <p className="text-sm text-zinc-400">{t("System follows this device's light or dark setting. Saved in this browser only.")}</p>
    </div>
  );
}

// Where things come from. TMDB's terms want its logo and its notice, word
// for word, in an About or Credits section: this is it. The "i" next to
// TMDB's logo elsewhere links here (/account#about).
function About({ waiting }) {
  const { hash } = useLocation();
  const card = useRef(null);
  // Only once the cards above it show: before then it would move down.
  useEffect(() => {
    if (!waiting && hash === '#about' && card.current) card.current.scrollIntoView({ block: 'start' });
  }, [hash, waiting]);
  return (
    <section id="about" ref={card} aria-labelledby="about-title" className="card max-w-xl scroll-mt-20 space-y-3 text-sm text-zinc-400">
      <h2 id="about-title" className="text-lg font-medium text-zinc-100">{t('About')}</h2>
      <TmdbLogo className="h-3" />
      <p>{t("Movies, TV, people, posters and Discover's Trending and Popular rows come from TMDB.")} {TMDB_NOTICE}</p>
      <p>{t('Trending and Popular books come from Open Library. Trailers play from YouTube.')}</p>
      <p>
        {t('Requests go to Radarr, Sonarr, Lidarr, Bindarr and Arcadarr. Book and comic details come through Bindarr, and game details through Arcadarr; each lists its own sources.')}
      </p>
      <p>
        {t("Music comes through Lidarr. Artists and albums Lidarr doesn't have yet come from MusicBrainz, and their covers from the Cover Art Archive.")}{' '}
        {t("Discover's Popular albums come from ListenBrainz, the open listening site of the same foundation.")}
      </p>
      <p>
        {t("Requestarr's words in Spanish, French, German and Portuguese (Brazil) were translated by machine, so some may be off. Fixes and new languages are welcome: {guide}.", {
          guide: (
            <a href="https://github.com/mrjustinstudio/requestarr/blob/main/TRANSLATING.md" className="text-amber-400 underline">
              {t('how to help translate')}
            </a>
          ),
        })}
      </p>
      <p>
        {t('Requestarr is free software under the GPL-3.0-or-later license.')}{' '}
        <a href="https://github.com/mrjustinstudio/requestarr" className="text-amber-400 underline">{t('Source code')}</a>
        {' · '}
        <a href={withBase(`/privacy?lang=${currentLanguage()}`)} className="text-amber-400 underline">{t('Privacy')}</a>
      </p>
    </section>
  );
}

// The cards that load their own data. They show once they have all answered
// (or after LATE_WAIT), so nothing moves while one comes in or turns out to
// have nothing to show; until then they're hidden (each keeps its place) with
// loading lines on top. The cards that need nothing from the server (picture,
// look, password, My data) come first and show at once, so the page has
// something real to paint straight away, and nothing above the late cards
// moves when they show. The cards after the late ones wait with them, since
// they'd move.
const LATE = ['alerts', 'place', 'channels', 'media', 'limits', 'signins'];
const LATE_WAIT = 4000;
function useLateCards() {
  const [waiting, setWaiting] = useState(() => new Set(LATE));
  const loaded = useCallback(
    (name) =>
      setWaiting((now) => {
        if (!now.has(name)) return now;
        const next = new Set(now);
        next.delete(name);
        return next;
      }),
    [],
  );
  useEffect(() => {
    const stop = setTimeout(() => setWaiting(new Set()), LATE_WAIT);
    return () => clearTimeout(stop);
  }, []);
  return [waiting.size > 0, loaded];
}

export default function Account({ user, onChanged, onPasswordChanged, onDeleted, onSignedOut }) {
  const [waiting, loaded] = useLateCards();
  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-semibold leading-tight">{t('My account')}</h1>
      <div className="grid items-start gap-6 xl:grid-cols-2">
        <ProfilePicture user={user} onChanged={onChanged} />
        <Appearance />
        <div className="card max-w-sm">
          <h2 className="mb-4 text-lg font-medium">
            {user.has_password ? t('Change my password') : t('Choose a Requestarr password')}
          </h2>
          {!user.has_password && (
            <p className="mb-3 text-sm text-zinc-400">
              {t('You sign in with a media server. A password lets you sign in without it too.')}
            </p>
          )}
          <ChangePassword onDone={onPasswordChanged} hasPassword={user.has_password} />
        </div>
        <MyData />
      </div>
      <div className="relative">
        {waiting && (
          <div className="absolute inset-x-0 top-0">
            <LoadingLines />
          </div>
        )}
        <div aria-busy={waiting} className={`grid items-start gap-6 xl:grid-cols-2${waiting ? ' invisible' : ''}`}>
          <MyLimits onLoaded={loaded} />
          <MediaAccounts user={user} onLoaded={loaded} />
          <SignIns onSignedOut={onSignedOut || onDeleted} onLoaded={loaded} />
          <LanguageAndCountry onChanged={onChanged} onLoaded={loaded} />
          <AlertChoices onLoaded={loaded} />
          <OwnChannels onLoaded={loaded} />
          <About waiting={waiting} />
          <DeleteProfile onDeleted={onDeleted} hasPassword={user.has_password} />
        </div>
      </div>
    </div>
  );
}
