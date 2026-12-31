import { useCallback, useEffect, useRef, useState } from 'react';
import { Link, Navigate, Route, Routes, useLocation, useMatch } from 'react-router';
import ArrowRight from 'lucide-react/icons/arrow-right';
import { api } from '../api.js';
import { KINDS, KIND_LABEL, fromLimit, kindsShown, toLimit } from '../kinds.js';
import { useEvenCards } from '../evenCards.js';
import ServiceCard, { CardBody, CardHead, HIDDEN, NotSetUp, SERVICES, SavedList, ServerCards } from './Connections.jsx';
import EditDialog, { FieldGroup } from '../components/EditDialog.jsx';
import { useToast } from '../toasts.js';
import { SEVERAL } from '../servers.js';
import SectionTabs from '../components/SectionTabs.jsx';
import WebhooksSection from './SettingsWebhooks.jsx';
import SignInSection from './SettingsMedia.jsx';
import RolesSection from './SettingsRoles.jsx';
import RoutingCard from './SettingsRouting.jsx';
import FormatChoice from '../components/FormatChoice.jsx';
import { NotAllowed, NotFound, LoadingLines } from '../components/PageStates.jsx';
import { withBase } from '../base.js';
import { useReadyKinds, useRefreshSetUp } from '../setUp.js';
import { byName, languageName, regionName } from '../place.js';
import { N, labels, midSentence, t, timeOfDay, tp } from '../i18n.js';
import { dateText, whenText, whenTime } from '../dates.js';
import { useConfirm } from '../confirm.js';
import SettingsPage from '../components/SettingsPage.jsx';
import { same, useSettingsForm } from '../settingsSave.js';

// Settings comes in sections, each at its own address (/settings/email...),
// listed with a line each on /settings (DESIGN-RULES B3.1), in the order
// of B3.2: Requestarr's own page, its connections and alerts, sign-in and
// roles, then keys and moving over from another app. A role that changes
// settings gets the shared ones; the rest stay with admins. Words are
// shown with t().
const SECTIONS = [
  { to: 'requests', label: N('Requests'), shared: true, about: N('How many requests each person gets, and how requests are followed.') },
  { to: 'connections', label: N('Connections'), shared: true, about: N('The apps requests go to, TMDB, links, cast photos and which server each request goes to.') },
  { to: 'email', label: N('Email'), shared: true, about: N('The mail account alert emails are sent from.') },
  { to: 'webhooks', label: N('Webhooks'), shared: true, about: N('Alerts to Discord, Slack and other services, and the alert apps people can add.') },
  { to: 'sign-in', label: N('Sign-in'), about: N('Plex, Jellyfin and Emby sign-in, watch history, and sign-in through your proxy.') },
  { to: 'roles', label: N('Roles'), about: N('What each role can ask for and do.') },
  { to: 'apps', label: N('Apps'), about: N('Keys for other apps that use Requestarr for people.') },
  { to: 'ombi', label: 'Ombi', about: N('Copy people and open requests over from Ombi.') },
  { to: 'seerr', label: 'Seerr', about: N('Copy people and open requests over from Overseerr, Jellyseerr or Seerr.') },
];

// /settings: every page with what it's for.
function SettingsIndex({ sections }) {
  return (
    <nav aria-label={t('Settings pages')}>
      <ul className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
        {sections.map((s) => (
          <li key={s.to}>
            <Link to={`/settings/${s.to}`} className="card block h-full transition-colors hover:border-zinc-600">
              <span className="block font-medium">{t(s.label)}</span>
              <span className="mt-1 block text-sm text-zinc-400">{t(s.about)}</span>
            </Link>
          </li>
        ))}
      </ul>
    </nav>
  );
}

// An admin-only section, or what a settings role sees there instead.
function adminOnly(isAdmin, to, element) {
  if (isAdmin) return element;
  const label = SECTIONS.find((s) => s.to === to)?.label ?? to;
  return <NotAllowed as="h2" title={t('Only admins can open Settings > {section}', { section: t(label) })} />;
}

export default function Settings({ isAdmin = true }) {
  const sections = isAdmin ? SECTIONS : SECTIONS.filter((s) => s.shared);
  const system = <NotAllowed as="h2" title={t('Only admins can open System')} />;
  const index = useMatch({ path: '/settings', end: true });
  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-semibold leading-tight">{t('Settings')}</h1>
      {!index && <SectionTabs base="/settings" sections={sections} label={t('Settings sections')} pick={t('Settings section')} />}
      <Routes>
        <Route path="connections" element={<SettingsPage key="connections"><ConnectionsSection /></SettingsPage>} />
        <Route path="sign-in" element={adminOnly(isAdmin, 'sign-in', <SettingsPage key="sign-in" advanced><SignInSection /></SettingsPage>)} />
        <Route path="requests" element={(
          <SettingsPage key="requests">
            <div className="grid gap-6 lg:grid-cols-2">
              <LimitsForm />
              <TrackingCard />
            </div>
          </SettingsPage>
        )} />
        <Route path="roles" element={adminOnly(isAdmin, 'roles', <SettingsPage key="roles"><RolesSection /></SettingsPage>)} />
        <Route path="email" element={<div className="max-w-4xl"><EmailCard /></div>} />
        <Route path="webhooks" element={<SettingsPage key="webhooks"><WebhooksSection /></SettingsPage>} />
        <Route path="apps" element={adminOnly(isAdmin, 'apps', <div className="max-w-4xl"><AppsCard /></div>)} />
        {/* Old addresses: Backup and Status are under System now. */}
        <Route path="backups" element={isAdmin ? <Navigate to="/system/backup" replace /> : system} />
        <Route path="status" element={isAdmin ? <Navigate to="/system/status" replace /> : system} />
        <Route path="ombi" element={adminOnly(isAdmin, 'ombi', <div className="max-w-4xl"><ImportCard source="ombi" /></div>)} />
        <Route path="seerr" element={adminOnly(isAdmin, 'seerr', <div className="max-w-4xl"><ImportCard key="seerr" source="seerr" /></div>)} />
        <Route index element={<SettingsIndex sections={sections} />} />
        <Route path="*" element={<NotFound as="h2" />} />
      </Routes>
      {isAdmin && <Version />}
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
  // A link to one app's card (Connect Lidarr): /settings/connections#lidarr.
  const { hash } = useLocation();
  // A newly connected app shows its kind everywhere at once.
  const refreshSetUp = useRefreshSetUp();
  const [error, setError] = useState(null);
  const grid = useEvenCards();
  // Whether each app answered lately, for its Connected pill: asked again
  // each minute while the page is in view, and when it comes back into
  // view (null: couldn't find out). Only the newest answer counts, and a
  // failed refresh keeps the last one.
  const [reach, setReach] = useState(undefined);
  const reachAsk = useRef(0);
  const loadReach = useCallback(() => {
    const ask = ++reachAsk.current;
    api('/settings/reach')
      .then((got) => ask === reachAsk.current && setReach(got))
      .catch(() => ask === reachAsk.current && setReach((was) => (was === undefined ? null : was)));
  }, []);

  useEffect(() => {
    api('/settings/services')
      .then(setServices)
      .catch((err) => setError(err.message));
  }, []);

  useEffect(() => {
    loadReach();
    const timer = setInterval(() => {
      if (!document.hidden) loadReach();
    }, 60000);
    const back = () => {
      if (!document.hidden) loadReach();
    };
    document.addEventListener('visibilitychange', back);
    return () => {
      clearInterval(timer);
      document.removeEventListener('visibilitychange', back);
    };
  }, [loadReach]);

  // Once per link: saving a card later doesn't jump back to it.
  const landed = useRef(null);
  useEffect(() => {
    if (!services || !hash || landed.current === hash) return;
    landed.current = hash;
    document.getElementById(hash.slice(1))?.scrollIntoView?.({ block: 'start' });
  }, [services, hash]);

  // One app's saved connection (`out`), or every Radarr, Sonarr and Lidarr
  // server after a change to one of them (`listing`).
  const saved = (name, out, listing) => {
    setServices((all) => {
      if (listing) {
        const def = (list) => (list || []).find((x) => x.is_default && !x.is_4k);
        const defaults = Object.fromEntries([...SEVERAL].map((s) => [s, def(listing[s]) || all[s]]));
        return { ...all, servers: listing, ...defaults };
      }
      const next = { ...all, [name]: out };
      if (all.servers && SEVERAL.has(name)) {
        const list = all.servers[name] || [];
        const at = list.findIndex((x) => x.id === out.id);
        next.servers = { ...all.servers, [name]: at >= 0 ? list.map((x, i) => (i === at ? out : x)) : [out, ...list] };
      }
      return next;
    });
    refreshSetUp();
    // A new address or key: its pill says how the new one answered.
    loadReach();
  };

  return (
    <div className="space-y-6">
      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      {!services && !error && <LoadingLines />}
      {/* Every card waits for the apps' list: drawn sooner, the other cards
          were pushed down when it came (a layout shift). The grid itself
          stays, for useEvenCards. */}
      <div ref={grid} className="grid items-start gap-6 lg:grid-cols-2 min-[112.5rem]:grid-cols-3">
        {services && SERVICES.filter((s) => s in services).map((s) => (SEVERAL.has(s) ? (
          <ServerCards key={s} service={s} list={services.servers?.[s]} fallback={services[s]} onSaved={saved} reach={reach} />
        ) : (
          <ServiceCard key={s} service={s} saved={services[s]} onSaved={saved} anchor={s}
            reach={reach === null ? null : reach?.[s]} />
        )))}
        {services?.lidarr?.ready && <MusicBrainzCard />}
        {services?.lidarr?.ready && <ListenBrainzCard />}
        {(services || error) && (
          <>
            <TmdbCard />
            <PlaceCard />
            <PhotosCard />
            <LinksCard />
            <YouTubeCard />
          </>
        )}
      </div>
      {services?.servers && <RoutingCard serversKey={JSON.stringify(services.servers)} />}
    </div>
  );
}

// Where "Open in Arcadarr" and "Read in Bookend" go: the addresses people
// open in a browser.
function LinksCard() {
  const [saved, setSaved] = useState(null);
  const [form, setForm] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    api('/settings/links')
      .then((r) => {
        setSaved(r);
        setForm({ arcadarr: r.arcadarr, bookend: r.bookend });
      })
      .catch((err) => setError(err.message));
  }, []);

  const { formProps } = useSettingsForm('links', {
    dirty: !!form && !same(form, { arcadarr: saved.arcadarr, bookend: saved.bookend }),
    save: async () => {
      setError(null);
      try {
        const r = await api('/settings/links', { method: 'PUT', body: form });
        setSaved(r);
        setForm({ arcadarr: r.arcadarr, bookend: r.bookend });
      } catch (err) {
        setError(err.message);
        throw err;
      }
    },
    discard: () => {
      setForm({ arcadarr: saved.arcadarr, bookend: saved.bookend });
      setError(null);
    },
  });

  return (
    <form className="card flex flex-col gap-3" aria-label={t('Links')} {...formProps}>
      <CardHead title={t('Links')}>
        {t('Books, comics and games that are there get a link to the app they live in: “Read in Bookend”, “Listen in Bookend” and “Open in Arcadarr”. Use the addresses people open in a browser.')}
      </CardHead>
      <CardBody>
        {form && (
          <>
            <label className="block space-y-1 text-sm">
              <span>Bookend</span>
              <input className="field" placeholder="https://books.example.org" value={form.bookend}
                onChange={(e) => setForm({ ...form, bookend: e.target.value })} />
            </label>
            <label className="block space-y-1 text-sm">
              <span>Arcadarr</span>
              <input className="field" placeholder={saved.arcadarr_default || 'https://games.example.org'}
                aria-describedby="links-arcadarr-about" value={form.arcadarr}
                onChange={(e) => setForm({ ...form, arcadarr: e.target.value })} />
            </label>
            <p id="links-arcadarr-about" className="text-xs text-zinc-500">
              {saved.arcadarr_default
                ? t('Blank uses the Arcadarr address above.')
                : t('Blank: no Arcadarr links until Arcadarr is connected above.')}
              {' '}{t('Blank Bookend: no Bookend links.')}
            </p>
          </>
        )}
        {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      </CardBody>
    </form>
  );
}

// YouTube channels: off unless turned on. Nothing adds them: a person adds
// each one by hand (in Pinchflat, say), then presses Mark done. Pinchflat's
// address is optional, for an "Open Pinchflat" link on approved requests.
const youtubeOf = (r) => ({ on: !!r.on, pinchflat: r.pinchflat || '' });

function YouTubeCard() {
  const [saved, setSaved] = useState(null);
  const [form, setForm] = useState(null);
  const [error, setError] = useState(null);
  const refreshSetUp = useRefreshSetUp();

  useEffect(() => {
    api('/settings/youtube')
      .then((r) => {
        setSaved(youtubeOf(r));
        setForm(youtubeOf(r));
      })
      .catch((err) => setError(err.message));
  }, []);

  const { formProps } = useSettingsForm('youtube', {
    dirty: !!form && !same(form, saved),
    save: async () => {
      setError(null);
      try {
        const r = youtubeOf(await api('/settings/youtube', { method: 'PUT', body: form }));
        setSaved(r);
        setForm(r);
        // Search, roles and Approvals offer YouTube channels at once.
        refreshSetUp();
      } catch (err) {
        setError(err.message);
        throw err;
      }
    },
    discard: () => {
      setForm(saved);
      setError(null);
    },
  });

  return (
    <form className="card flex flex-col gap-3" aria-label={t('YouTube channels')} {...formProps}>
      <CardHead title={t('YouTube channels')}>
        {t("People ask for a channel on Search. Nothing adds it for you: someone adds each channel by hand, in Pinchflat or another tool, then presses Mark done on Approvals. Requestarr never talks to YouTube or Pinchflat.")}
      </CardHead>
      <CardBody>
        {form && (
          <>
            <label className="flex min-h-11 cursor-pointer items-center gap-3 text-sm">
              <input type="checkbox" className="size-5 accent-amber-400" checked={form.on}
                onChange={(e) => setForm({ ...form, on: e.target.checked })} />
              {t('Take requests for YouTube channels')}
            </label>
            <label className="block space-y-1 text-sm">
              <span>{t('Pinchflat address (optional)')}</span>
              <input className="field" placeholder="https://youtube.example.org" aria-describedby="youtube-pinchflat-about"
                value={form.pinchflat} onChange={(e) => setForm({ ...form, pinchflat: e.target.value })} />
            </label>
            <p id="youtube-pinchflat-about" className="text-xs text-zinc-500">
              {t('With it, approved channels get an Open Pinchflat link. Turning requests off keeps the ones already made.')}
            </p>
          </>
        )}
        {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      </CardBody>
    </form>
  );
}

const APP_NAME = {
  radarr: 'Radarr',
  sonarr: 'Sonarr',
  lidarr: 'Lidarr',
  bindarr: 'Bindarr',
  arcadarr: 'Arcadarr',
  audiobookshelf: 'Audiobookshelf',
  bazarr: 'Bazarr',
};
const WHERE_HOOK = labels({
  radarr: N('Radarr: Settings, Connect, +, Webhook. Tick On Grab, On Import and On Upgrade, method POST.'),
  sonarr: N('Sonarr: Settings, Connect, +, Webhook. Tick On Grab, On Import and On Upgrade, method POST.'),
  lidarr: N('Lidarr: Settings, Connect, +, Webhook. Tick On Grab, On Release Import and On Upgrade, method POST.'),
  bindarr: N('Bindarr: Settings, Notifications, Generic webhook URL, with the grab and import events on.'),
  arcadarr: N('Arcadarr: Settings, Notifications, Generic webhook, URL.'),
});

function lastLine(name, last) {
  if (!last) return t('{app}: not checked yet', { app: APP_NAME[name] });
  const when = timeOfDay(new Date(last.at));
  const vars = { app: APP_NAME[name], checked: last.checked, when, changed: last.changed };
  let text = last.changed
    ? t('{app}: {checked} checked at {when}, {changed} moved on', vars)
    : t('{app}: {checked} checked at {when}', vars);
  if (last.problems.length) text += ` · ${last.problems[0]}`;
  return text;
}

// How requests are followed to "ready": the regular check, "Check now",
// and the webhook addresses for each app.
function TrackingCard() {
  const ask = useConfirm();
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
        tp(r.checked, 'Checked {n} request: {changed} moved on, {ready} ready.', 'Checked {n} requests: {changed} moved on, {ready} ready.', { changed: r.changed, ready: r.ready }) +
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
    const sure = await ask({
      title: t('Make new webhook addresses?'),
      body: t('The old ones stop working, so paste the new ones into each app.'),
      confirm: t('Make new addresses'),
    });
    if (!sure) return;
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
        <h2 className="text-lg font-medium">{t('Following requests')}</h2>
        <p className="mt-1 text-sm text-zinc-400">
          {info && info.minutes > 0
            ? t('Every {minutes} minutes Requestarr asks each app how approved requests are doing.', { minutes: info.minutes })
            : t('The regular check is off.')}
          {' '}{t('A webhook from an app makes it check that app right away. The addresses below are secret: anyone with one can only start a check.')}
        </p>
      </div>
      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      {info && (
        <>
          <ul className="space-y-1 text-xs text-zinc-500">
            {/* Every app is checked; only some can send webhooks (Audiobookshelf can't). */}
            {(info.apps || Object.keys(info.hooks)).map((name) => <li key={name}>{lastLine(name, info.last[name])}</li>)}
          </ul>
          <div className="flex flex-wrap gap-2">
            <button className="btn" disabled={busy} onClick={checkNow}>{t('Check now')}</button>
            <button className="btn-quiet" onClick={newAddresses}>{t('New webhook addresses')}</button>
          </div>
          {result && <p role="status" className="text-sm text-emerald-400">{result}</p>}
          <div className="space-y-3">
            {Object.entries(info.hooks).map(([name, path]) => {
              const url = `${window.location.origin}${withBase(path)}`;
              return (
                <div key={name}>
                  <p className="text-xs text-zinc-400">{WHERE_HOOK[name]}</p>
                  <div className="mt-1 flex gap-2">
                    <input className="field min-w-0 flex-1 font-mono text-xs" readOnly value={url}
                      aria-label={t('{app} webhook address', { app: APP_NAME[name] })} onFocus={(e) => e.target.select()} />
                    <button className="btn-quiet" onClick={() => copy(name, url)}>
                      {copied === name ? t('Copied') : t('Copy')}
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

// The saved limits, as the form's text boxes hold them.
function limitsForm(p) {
  return {
    days: String(p.days),
    defaults: Object.fromEntries(KINDS.map((k) => [k, fromLimit(p.defaults[k])])),
    better: String(p.better_per_day ?? 3),
  };
}

function LimitsForm() {
  const shown = kindsShown(useReadyKinds());
  const [start, setStart] = useState(null);
  const [form, setForm] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    api('/settings/limits')
      .then((p) => {
        setStart(limitsForm(p));
        setForm(limitsForm(p));
      })
      .catch((err) => setError(err.message));
  }, []);

  const save = async () => {
    const values = Object.fromEntries(KINDS.map((k) => [k, toLimit(form.defaults[k])]));
    const span = Number(form.days);
    const perDay = Number(form.better);
    let wrong = null;
    if (!Number.isInteger(span) || span < 1 || span > 365) wrong = t('The window is 1 to 365 days.');
    else if (Object.values(values).some((v) => Number.isNaN(v))) wrong = t('Limits are whole numbers, or blank for no limit.');
    else if (!form.better.trim() || !Number.isInteger(perDay) || perDay < 0 || perDay > 100) wrong = t('Better copies a day is 0 to 100.');
    setError(wrong);
    if (wrong) throw new Error(wrong);
    try {
      const p = await api('/settings/limits', { method: 'PUT', body: { days: span, defaults: values, better_per_day: perDay } });
      setStart(limitsForm(p));
      setForm(limitsForm(p));
    } catch (err) {
      setError(err.message);
      throw err;
    }
  };

  const { formProps } = useSettingsForm('limits', {
    dirty: !!form && !same(form, start),
    save,
    discard: () => {
      setForm(start);
      setError(null);
    },
  });

  return (
    <form {...formProps} className="card space-y-4" aria-label={t('Request limits')}>
      <div>
        <h2 className="text-lg font-medium">{t('Request limits')}</h2>
        <p className="mt-1 text-sm text-zinc-400">
          {t('How many requests each person gets over a number of days, for example 10 movies every 7 days. Leave a box blank for no limit. You can give a user their own limits on the Users page. Admins have no limit.')}
        </p>
      </div>
      {!form ? (
        error ? <p role="alert" className="text-sm text-red-400">{error}</p> : <LoadingLines />
      ) : (
        <>
          <label className="flex items-center gap-3 text-sm">
            <span className="w-28">{t('Every')}</span>
            <input className="field w-24" inputMode="numeric" aria-label={t('Days')} value={form.days}
              onChange={(e) => setForm({ ...form, days: e.target.value })} />
            <span>{t('days')}</span>
          </label>
          {shown.map((k) => (
            <label key={k} className="flex items-center gap-3 text-sm">
              <span className="w-28">{KIND_LABEL[k]}</span>
              <input className="field w-24" inputMode="numeric" placeholder={t('No limit')} aria-label={t('{kind} limit', { kind: KIND_LABEL[k] })}
                value={form.defaults[k]} onChange={(e) => setForm({ ...form, defaults: { ...form.defaults, [k]: e.target.value } })} />
            </label>
          ))}
          <div className="space-y-1 border-t border-zinc-800 pt-4">
            <label className="flex items-center gap-3 text-sm">
              <span className="w-28">{t('Better copies')}</span>
              <input className="field w-24" inputMode="numeric" aria-label={t('Better copies a day')} value={form.better}
                onChange={(e) => setForm({ ...form, better: e.target.value })} />
              <span>{t('a day')}</span>
            </label>
            <p className="text-xs text-zinc-500">
              {t("How many times a day each person can ask for a better copy of something on the server. 0 turns it off. They don't count toward the limits above.")}
            </p>
          </div>
          {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
        </>
      )}
    </form>
  );
}

// The free TMDB key behind Discover's Trending and Popular rows.
function TmdbCard() {
  const ask = useConfirm();
  const toast = useToast();
  const [keySet, setKeySet] = useState(null);
  const [open, setOpen] = useState(false);
  const [key, setKey] = useState('');
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api('/settings/tmdb')
      .then((r) => setKeySet(r.key_set))
      .catch((err) => setError(err.message));
  }, []);

  const run = async (work) => {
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
  const close = () => {
    setKey('');
    setError(null);
    setNotice(null);
    setOpen(false);
  };
  const test = () => run(async () => {
    const r = await api('/settings/tmdb/test', { method: 'POST', body: { key: key.trim() || null } });
    setNotice(r.detail);
  });
  const save = () => run(async () => {
    const r = await api('/settings/tmdb', { method: 'PUT', body: { key: key.trim() } });
    setKeySet(r.key_set);
    close();
    toast.done(t('Saved. Discover now shows Trending and Popular.'));
  });
  const remove = async () => {
    const sure = await ask({
      title: t('Remove the TMDB key?'),
      body: t("Discover's Trending and Popular rows stop until a key is pasted again."),
      confirm: t('Remove'),
    });
    if (!sure) return;
    run(async () => {
      const r = await api('/settings/tmdb', { method: 'DELETE' });
      setKeySet(r.key_set);
      close();
      toast.done(t('The TMDB key is removed.'));
    });
  };
  const edit = () => {
    setError(null);
    setNotice(null);
    setOpen(true);
  };

  return (
    <div className="card flex flex-col gap-3">
      <CardHead title="TMDB" badge={keySet && t('Key saved')} onEdit={keySet && !open && edit}>
        {t("Discover's Trending and Popular rows come from TMDB. Get a free key at themoviedb.org (sign in, Settings, API) and paste either the API key or the read access token. Search works without it.")}
      </CardHead>
      <CardBody>
        {keySet ? (
          <SavedList rows={[[t('Key'), t(HIDDEN)]]} />
        ) : keySet === false && (
          <NotSetUp onSetUp={edit} label={t('Set up {title}', { title: 'TMDB' })} />
        )}
        {!open && error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      </CardBody>
      {open && (
        <EditDialog title={keySet ? t('Edit {title}', { title: 'TMDB' }) : t('Set up {title}', { title: 'TMDB' })}
          onClose={close} onSave={save} onTest={test} busy={busy} error={error} notice={notice}
          canTest={keySet || key.trim().length >= 10} canSave={key.trim().length >= 10}
          onDelete={keySet ? remove : null}>
          <input className="field" type="password" autoComplete="off" aria-label={t('TMDB key')} data-autofocus
            placeholder={keySet ? t('Key saved (paste a new one to change it)') : t('TMDB key')}
            value={key} onChange={(e) => setKey(e.target.value)} />
        </EditDialog>
      )}
    </div>
  );
}

// Everyone's language for TMDB's titles and country for Popular rows and
// Where to watch, until they pick their own on My account.
function PlaceCard() {
  const [data, setData] = useState(null);
  const [form, setForm] = useState(null);
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);

  useEffect(() => {
    api('/settings/tmdb')
      .then((d) => {
        if (!d.languages) return;
        setData(d);
        setForm({ language: d.language, region: d.region });
      })
      .catch(() => {});
  }, []);

  const { formProps } = useSettingsForm('place', {
    dirty: !!form && !same(form, { language: data.language, region: data.region }),
    save: async () => {
      setError(null);
      setNotice(null);
      try {
        await api('/settings/tmdb/place', { method: 'PUT', body: form });
        setData({ ...data, ...form });
        setNotice(t("Saved. Everyone who hasn't picked their own follows it."));
      } catch (err) {
        setError(err.message);
        throw err;
      }
    },
    discard: () => {
      setForm({ language: data.language, region: data.region });
      setError(null);
    },
  });

  if (!form) return null;
  return (
    <form className="card flex flex-col gap-3" {...formProps} aria-label={t('Language and country')}>
      <CardHead title={t('Language and country')}>
        {t("The language TMDB's titles and descriptions come in, and the country Discover's Popular rows and Where to watch follow. Each person can pick their own on My account.")}
      </CardHead>
      <CardBody>
        <label className="block text-sm">
          {t('Language')}
          <select className="field mt-1" value={form.language} onChange={(e) => setForm({ ...form, language: e.target.value })}>
            {byName(data.languages, languageName).map((code) => (
              <option key={code} value={code}>{languageName(code)}</option>
            ))}
          </select>
        </label>
        <label className="block text-sm">
          {t('Country')}
          <select className="field mt-1" value={form.region} onChange={(e) => setForm({ ...form, region: e.target.value })}>
            {byName(data.regions, regionName).map((code) => (
              <option key={code} value={code}>{regionName(code)}</option>
            ))}
          </select>
        </label>
        {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
        {notice && <p role="status" className="text-sm text-emerald-400">{notice}</p>}
      </CardBody>
    </form>
  );
}

// Artists and albums Lidarr doesn't have yet are looked up on MusicBrainz
// (covers from the Cover Art Archive). Off: only what Lidarr itself finds.
function MusicBrainzCard() {
  const { on, error, change } = useSavedSwitch('musicbrainz', '/settings/musicbrainz', 'on');
  return (
    <div className="card flex flex-col gap-3">
      <CardHead title="MusicBrainz">
        {t("For artists and albums Lidarr doesn't have yet, Requestarr asks MusicBrainz for the albums and tracks. Only the artist's or album's MusicBrainz id is sent, never who asked, and answers are kept for up to a day. Requestarr fetches the covers from the Cover Art Archive, so browsers never visit it.")}
      </CardHead>
      <CardBody>
        {on !== null && (
          <label className="flex min-h-11 cursor-pointer items-center gap-3 text-sm">
            <input type="checkbox" role="switch" className="size-5 accent-amber-400" checked={on}
              onChange={(e) => change(e.target.checked)} />
            {t('Look up artists and albums on MusicBrainz')}
          </label>
        )}
        {on === false && (
          <p className="text-sm text-zinc-400">
            {t("Off: an artist's page lists only what Lidarr's album search finds, and an album's tracks show once Lidarr has it.")}
          </p>
        )}
        {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      </CardBody>
    </div>
  );
}

// What came of the last ask: the list's age and size, or why there's none.
function ListenBrainzState({ answer }) {
  const { list, problem } = answer;
  return (
    <div role="status" className="flex flex-col gap-1 text-sm text-zinc-400">
      <p>
        {list
          ? tp(list.albums, 'Last list: {when}, {n} album.', 'Last list: {when}, {n} albums.', { when: whenText(list.at) })
          : t('No list yet.')}
        {list && !list.shown && ` ${t("It's too old to show, so Discover's Music tab has no Popular albums until a new one comes.")}`}
      </p>
      {problem && (
        <p className="text-amber-400">
          {problem.what === 'browser_check'
            ? t("ListenBrainz asked for a browser check, so there's no new list this time.")
            : t("ListenBrainz didn't answer, so there's no new list this time.")}
          {problem.again_at && ` ${t('Requestarr asks again after {time}.', { time: whenTime(problem.again_at) })}`}
        </p>
      )}
    </div>
  );
}

function ListenBrainzCard() {
  const { on, error, change, answer } = useSavedSwitch('listenbrainz', '/settings/listenbrainz', 'on');
  return (
    <div className="card flex flex-col gap-3">
      <CardHead title="ListenBrainz">
        {t("For Discover's Popular albums, Requestarr asks ListenBrainz once a day for the albums most played on its site last week. Only Requestarr's name, version and website address (requestarr.app) are sent, nothing about the server or its people. Requestarr fetches the covers from the Cover Art Archive, so browsers never visit it.")}
      </CardHead>
      <CardBody>
        {on !== null && (
          <label className="flex min-h-11 cursor-pointer items-center gap-3 text-sm">
            <input type="checkbox" role="switch" className="size-5 accent-amber-400" checked={on}
              onChange={(e) => change(e.target.checked)} />
            {t('Show popular albums from ListenBrainz')}
          </label>
        )}
        {on === false && (
          <p className="text-sm text-zinc-400">
            {t("Off: ListenBrainz is never asked, and Discover's Music tab has no Popular albums.")}
          </p>
        )}
        {on && answer?.on && <ListenBrainzState answer={answer} />}
        {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      </CardBody>
    </div>
  );
}

// One saved on/off setting (``field`` of ``path``'s answer), changed with
// the page's Save changes.
function useSavedSwitch(key, path, field) {
  const [saved, setSaved] = useState(null);
  const [on, setOn] = useState(null);
  const [error, setError] = useState(null);
  // The whole last answer, for a card that shows more than the switch.
  const [answer, setAnswer] = useState(null);

  useEffect(() => {
    api(path)
      .then((r) => {
        setSaved(r[field]);
        setOn(r[field]);
        setAnswer(r);
      })
      .catch((err) => setError(err.message));
  }, [path, field]);

  useSettingsForm(key, {
    dirty: on !== null && on !== saved,
    save: async () => {
      setError(null);
      try {
        const got = await api(path, { method: 'PUT', body: { [field]: on } });
        setSaved(got[field]);
        setOn(got[field]);
        setAnswer(got);
      } catch (err) {
        setError(err.message);
        throw err;
      }
    },
    discard: () => {
      setOn(saved);
      setError(null);
    },
  });
  return { on, error, change: setOn, answer };
}

// Cast photos TMDB doesn't have come from Plex, then Wikimedia Commons. A
// small badge on each photo can say where it came from.
function PhotosCard() {
  const { on: badges, error, change } = useSavedSwitch('photos', '/settings/photos', 'badges');
  return (
    <div className="card flex flex-col gap-3">
      <CardHead title={t('Cast photos')}>
        {t("When TMDB has no photo of someone, Requestarr uses the one in that title's Plex item, then their Wikidata photo from Wikimedia Commons (matched by their TMDB number, never by name; the photographer is credited on their page). People with no photo anywhere get a film strip with their initials.")}
      </CardHead>
      <CardBody>
        {badges !== null && (
          <label className="flex min-h-11 cursor-pointer items-center gap-3 text-sm">
            <input type="checkbox" className="size-5 accent-amber-400" checked={badges}
              onChange={(e) => change(e.target.checked)} />
            {t('Show a small badge on each photo saying where it came from (TMDB, Plex or Wikimedia)')}
          </label>
        )}
        {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      </CardBody>
    </div>
  );
}

// Keys for other apps, like The Vault, to ask for things for people here.
// Each request is still the person's own: their limits, approval and alerts.
// FormatChoice shows the words with t().
const KEY_SCOPES = [['app', N('App key')], ['admin', N('Admin key')]];

function AppsCard() {
  const ask = useConfirm();
  const [keys, setKeys] = useState(null);
  const [name, setName] = useState('');
  const [scope, setScope] = useState('app');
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
      const r = await api('/settings/apps', { method: 'POST', body: { name: name.trim(), scope } });
      const { key, ...shown } = r;
      setMade({ id: r.id, name: r.name, key, scope: r.scope });
      setKeys([...(keys || []), shown]);
      setName('');
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const remove = async (k) => {
    const sure = await ask({
      title: t('Remove the key for {name}?', { name: k.name }),
      body: t('{name} stops working with Requestarr until you give it a new key.', { name: k.name }),
      confirm: t('Remove key'),
    });
    if (!sure) return;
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
        <h2 className="text-lg font-medium">{t('Apps')}</h2>
        <p className="mt-1 text-sm text-zinc-400">
          {t("An app key lets another app, like The Vault, ask for things for people here. It sends its key and the person's user name, and the request is that person's: their limits, approval and alerts. Make one key per app.")}
        </p>
        <p className="mt-1 text-sm text-zinc-400">
          {t('An admin key is for your own scripts and dashboards. It acts as you, and can do what you can except make keys and restore backups. Keep it as safe as a password.')}
        </p>
      </div>
      {keys && keys.length > 0 && (
        <ul className="space-y-1 text-sm">
          {keys.map((k) => (
            <li key={k.id} className="flex items-center justify-between gap-2">
              <span>
                {k.name} <span className="text-zinc-500">{k.prefix}…</span>
                <span className="ml-2 text-xs text-zinc-400">
                  {k.scope === 'admin'
                    ? (k.acts_as ? t('admin key, acts as {name}', { name: k.acts_as }) : t('admin key'))
                    : t('app key')}
                </span>
                <span className="ml-2 text-xs text-zinc-500">
                  {k.last_used_at ? t('last used {date}', { date: dateText(k.last_used_at) }) : t('not used yet')}
                </span>
              </span>
              <button type="button" className="btn-quiet shrink-0" disabled={busy} onClick={() => remove(k)}
                aria-label={t('Remove the key for {name}', { name: k.name })}>{t('Remove')}</button>
            </li>
          ))}
        </ul>
      )}
      {made && (
        <div role="status" className="space-y-1 rounded-sm border border-amber-700 bg-amber-950/40 p-3 text-sm">
          <p>
            {made.scope === 'admin'
              ? t("Copy this admin key for {name} now. It won't be shown again.", { name: made.name })
              : t("Copy this key into {name} now. It won't be shown again.", { name: made.name })}
          </p>
          <code className="block select-all break-all text-amber-200">{made.key}</code>
        </div>
      )}
      <FormatChoice value={scope} onChange={setScope} label={t('Kind of key')} choices={KEY_SCOPES} />
      <input className="field" aria-label={t('App name')}
        placeholder={scope === 'admin' ? t('Name, like My dashboard') : t('App name, like The Vault')} maxLength={64}
        value={name} onChange={(e) => setName(e.target.value)} />
      <button className="btn" disabled={busy || !name.trim()}>{t('Make a key')}</button>
      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
    </form>
  );
}

// Email for everyone's alerts. Pick a provider and its server fills in;
// "Other" takes any mail server. Each install uses its own mail account.
function EmailCard() {
  const ask = useConfirm();
  const toast = useToast();
  const [saved, setSaved] = useState(null);
  const [open, setOpen] = useState(false);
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
  const ready = !!saved?.email_ready;

  // What's typed, as Save and Test send it; null (with the reason shown) if
  // the port is wrong.
  const typed = () => {
    const port = Number(form.smtp_port);
    if (other && (!Number.isInteger(port) || port < 1 || port > 65535)) {
      setError(t('The port is a number from 1 to 65535.'));
      return null;
    }
    return { ...form, smtp_port: other ? port : null, smtp_password: password || null };
  };

  const close = () => {
    if (saved) show(saved);
    setError(null);
    setNotice(null);
    setOpen(false);
  };

  const save = () => {
    const body = typed();
    if (!body) return;
    run(async () => {
      show(await api('/settings/alerts', { method: 'PUT', body }));
      setOpen(false);
      toast.done(t('Saved. Send a test email to check it.'));
    });
  };

  // In the window, Test sends with what's typed; on the card, with what's saved.
  const sendTest = (settings) =>
    run(async () => {
      await api('/settings/alerts/test', { method: 'POST', body: { to: testTo.trim() || null, ...(settings && { settings }) } });
      setNotice(t('Test email sent. Check that inbox (and its spam folder).'));
    });

  const stop = async () => {
    const sure = await ask({
      title: t('Stop sending email?'),
      body: t("The mail account and its password are forgotten; alerts still reach everyone's Alerts page."),
      confirm: t('Stop sending email'),
    });
    if (!sure) return;
    run(async () => {
      show(await api('/settings/alerts', { method: 'DELETE' }));
      setOpen(false);
      toast.done(t('Email is off. The mail account and its password are forgotten.'));
    });
  };

  const edit = () => {
    setError(null);
    setNotice(null);
    setOpen(true);
  };

  const field = (name, label, props = {}) => (
    <label className="block text-sm">
      <span className="mb-1 block text-zinc-400">{label}</span>
      <input className="field" value={form[name]} onChange={set(name)} {...props} />
    </label>
  );

  // Enter in the test box sends the test (in the window, with what's typed),
  // never Save.
  const testBox = (onEnter) => (
    <label className="block text-sm">
      <span className="mb-1 block text-zinc-400">{t('Send a test to')}</span>
      <input className="field" type="email" aria-label={t('Test email address')} data-not-setting
        placeholder={t("Your address (or leave empty to use My account's)")}
        value={testTo} onChange={(e) => setTestTo(e.target.value)}
        onKeyDown={(e) => {
          if (e.key !== 'Enter' || e.nativeEvent?.isComposing || e.keyCode === 229) return;
          e.preventDefault();
          if (!busy) onEnter();
        }} />
    </label>
  );
  const testTyped = () => {
    const s = typed();
    if (s) sendTest(s);
  };

  return (
    <div className="card space-y-3">
      <CardHead title={t('Email')} badge={ready && t('On')} onEdit={ready && !open && edit}>
        {t('Everyone gets alerts on their Alerts page. To email them too, set up the account emails are sent from here; then each person adds their own address and picks their alerts on My account.')}
      </CardHead>
      {!form ? (
        error ? <p role="alert" className="text-sm text-red-400">{error}</p> : <LoadingLines />
      ) : ready ? (
        <>
          <SavedList
            rows={[
              [t('Sends with'), saved.providers.find((p) => p.id === saved.smtp_provider)?.name || saved.smtp_provider],
              saved.smtp_provider === 'other' && [t('Mail server'), `${saved.smtp_host}:${saved.smtp_port}`],
              [t('From'), saved.smtp_from_name ? `${saved.smtp_from_name} <${saved.smtp_from}>` : saved.smtp_from],
              saved.smtp_username && [t('Login'), saved.smtp_username],
              [t('Password'), saved.smtp_password_set ? t(HIDDEN) : t('None')],
              [t('Links in emails'), saved.public_url || t('Not set')],
            ]}
          />
          {!open && error && <p role="alert" className="text-sm text-red-400">{error}</p>}
          {!open && notice && <p role="status" className="text-sm text-emerald-400">{notice}</p>}
          <div className="flex flex-wrap items-end gap-2 border-t border-zinc-800 pt-3">
            <div className="flex-1">{testBox(() => sendTest(null))}</div>
            <button type="button" className="btn-quiet" disabled={busy} onClick={() => sendTest(null)}>{t('Send test email')}</button>
          </div>
        </>
      ) : (
        <NotSetUp onSetUp={edit} label={t('Set up email')} />
      )}
      {open && form && (
        <EditDialog title={ready ? t('Edit email') : t('Set up email')}
          onClose={close} onSave={save} busy={busy} error={error} notice={notice}
          onTest={testTyped}
          canTest={!!provider && provider.works !== false} canSave={!!provider && provider.works !== false}
          onDelete={ready ? stop : null} deleteLabel={t('Stop sending email')}>
          <FieldGroup title={t('Mail account')}>
            <label className="block text-sm">
              <span className="mb-1 block text-zinc-400">{t('Send email with')}</span>
              <select className="field" aria-label={t('Mail provider')} value={form.smtp_provider} onChange={set('smtp_provider')} data-autofocus>
                <option value="">{t('Pick one…')}</option>
                {saved.providers.map((p) => (
                  <option key={p.id} value={p.id}>{p.name}</option>
                ))}
              </select>
            </label>
            {provider && (
              <p className="text-sm text-zinc-400">
                {provider.help}{' '}
                {provider.link && (
                  <a href={provider.link} target="_blank" rel="noreferrer" className="text-amber-400 underline">
                    {t("{name}'s help page", { name: provider.name.replace(/ \(.*\)$/, '') })}
                  </a>
                )}
              </p>
            )}
            {provider && provider.works !== false && (
              <>
                {other && (
                  <div className="grid gap-3 sm:grid-cols-3">
                    <div className="sm:col-span-2">{field('smtp_host', t('Mail server'), { placeholder: 'smtp.example.com' })}</div>
                    {field('smtp_port', t('Port'), { inputMode: 'numeric' })}
                    <label className="block text-sm sm:col-span-3">
                      <span className="mb-1 block text-zinc-400">{t('Security')}</span>
                      <select className="field" aria-label={t('Mail security')} value={form.smtp_security} onChange={set('smtp_security')}>
                        <option value="starttls">{t('STARTTLS (usually port 587)')}</option>
                        <option value="ssl">{t('SSL (usually port 465)')}</option>
                        <option value="none">{t('None (a mail relay at home)')}</option>
                      </select>
                    </label>
                  </div>
                )}
                {askLogin && field('smtp_username', other ? t('Mail user name (if it needs one)') : t('SMTP login from {name}', { name: provider.name.replace(/ \(.*\)$/, '') }), { autoComplete: 'off' })}
                <label className="block text-sm">
                  <span className="mb-1 block text-zinc-400">{provider.password}</span>
                  <input className="field" type="password" autoComplete="new-password" aria-label={t('Mail password or key')}
                    placeholder={saved.smtp_password_set ? t('Saved (paste a new one to change it)') : t('Paste the {what}', { what: midSentence(provider.password) })}
                    value={password} onChange={(e) => setPassword(e.target.value)} />
                </label>
              </>
            )}
          </FieldGroup>
          {provider && provider.works !== false && (
            <>
              <FieldGroup title={t('What emails show')}>
                <div className="grid gap-3 sm:grid-cols-2">
                  {field('smtp_from', t('Send from this address'), { type: 'email', autoComplete: 'off', placeholder: 'requests@example.com' })}
                  {field('smtp_from_name', t('Name emails show'), { placeholder: 'Requestarr' })}
                </div>
                {field('public_url', t('Requestarr address for links in emails'), { placeholder: 'https://requests.example.com' })}
              </FieldGroup>
              <FieldGroup title={t('Test')}>
                {testBox(testTyped)}
              </FieldGroup>
            </>
          )}
        </EditDialog>
      )}
    </div>
  );
}

// Copy users and open requests from Ombi or Seerr, through their APIs. Trial run first.
// How often the page asks how a trial run or copy is going.
const OMBI_POLL_MS = 1000;

function ombiProgress(job) {
  const vars = { step: job.step, done: job.done, total: job.total, seconds: Math.round(job.seconds) };
  if (job.dry_run) {
    return job.total
      ? t('Trial run: {step} ({done} of {total})… {seconds} s so far', vars)
      : t('Trial run: {step}… {seconds} s so far', vars);
  }
  return job.total
    ? t('Copying: {step} ({done} of {total})… {seconds} s so far', vars)
    : t('Copying: {step}… {seconds} s so far', vars);
}

// What the import card says for each app it copies from. Overseerr and
// Jellyseerr answer like Seerr (the two joined).
const IMPORTS = {
  ombi: {
    path: '/settings/ombi',
    name: 'Ombi',
    title: N('Import from Ombi'),
    intro: N("Copies Ombi's users and their open movie and TV requests. Requestarr only reads from Ombi; nothing there changes. Connect Radarr and Sonarr and add the TMDB key first: Ombi keeps shows by their TMDB number."),
    address: N("Ombi's address"),
    addressLabel: N('Ombi address'),
    placeholder: 'http://192.168.1.10:3579',
    key: N("Ombi's API key (Ombi: Settings, Ombi)"),
    keyLabel: N('Ombi API key'),
    forgotten: N("Ombi's address and key are forgotten."),
    connected: (n) => tp(n, 'Connected. Ombi has {n} user. Do a trial run next.', 'Connected. Ombi has {n} users. Do a trial run next.'),
    answers: (n) => tp(n, 'Ombi answers. It has {n} user.', 'Ombi answers. It has {n} users.'),
    slow: N('A big Ombi can take a few minutes; you can leave this page and come back.'),
    whoHelp: N('Whose requests go where. If an Ombi user is someone who is already a user here, pick them, then do a trial run again.'),
    admin: N('{name} (Ombi admin)'),
  },
  seerr: {
    path: '/settings/seerr',
    name: 'Seerr',
    title: N('Import from Overseerr, Jellyseerr or Seerr'),
    intro: N("Copies the users and their open movie and TV requests from Overseerr, Jellyseerr or Seerr (they work the same way). Requestarr only reads from it; nothing there changes. Connect Radarr and Sonarr first. People with a Plex, Jellyfin or Emby account there keep signing in with it."),
    address: N("Seerr's address"),
    addressLabel: N('Seerr address'),
    placeholder: 'http://192.168.1.10:5055',
    key: N("Seerr's API key (Seerr: Settings, General)"),
    keyLabel: N('Seerr API key'),
    forgotten: N("Seerr's address and key are forgotten."),
    connected: (n) => tp(n, 'Connected. Seerr has {n} user. Do a trial run next.', 'Connected. Seerr has {n} users. Do a trial run next.'),
    answers: (n) => tp(n, 'Seerr answers. It has {n} user.', 'Seerr answers. It has {n} users.'),
    slow: N('A big Seerr can take a few minutes; you can leave this page and come back.'),
    whoHelp: N('Whose requests go where. If a Seerr user is someone who is already a user here, pick them, then do a trial run again.'),
    admin: N('{name} (Seerr admin)'),
  },
};

function ImportCard({ source }) {
  const ask = useConfirm();
  const toast = useToast();
  const words = IMPORTS[source];
  const path = words.path;
  const [saved, setSaved] = useState(null);
  // The edit window with the address and key.
  const [open, setOpen] = useState(false);
  const [testNote, setTestNote] = useState(null);
  const [url, setUrl] = useState('');
  const [key, setKey] = useState('');
  const [report, setReport] = useState(null);
  const [tried, setTried] = useState(false);
  // The last run was the real copy (not a trial run).
  const [copied, setCopied] = useState(false);
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);
  // A trial run or copy going on in the background, followed until it ends.
  const [job, setJob] = useState(null);
  const timer = useRef(null);
  // Each user there and the profile they go to (from the last run), the
  // profiles here and the choices saved so far.
  const [people, setPeople] = useState(null);
  const [profiles, setProfiles] = useState([]);
  const [matches, setMatches] = useState({});

  const loadMatches = () =>
    api(`${path}/matches`)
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
        api(`${path}/import`)
          .then((next) => {
            if (next && next.id === j.id) {
              follow(next);
              return;
            }
            setJob(null);
            setError(t('The run stopped because Requestarr restarted. Start it again.'));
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
    setCopied(!j.result.dry_run);
    setPeople(j.result.users || null);
    loadMatches();
    if (!j.result.dry_run && !quiet) setNotice(t('Copied.'));
  };

  useEffect(() => {
    api(path)
      .then((s) => {
        setSaved(s);
        setUrl(s.url || '');
      })
      .catch((err) => setError(err.message));
    // A run started before this page opened (or before a reload).
    api(`${path}/import`)
      .then((j) => follow(j, { quiet: true }))
      .catch(() => {});
    return () => clearTimeout(timer.current);
  }, []);

  const run = async (fn) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    setTestNote(null);
    try {
      await fn();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const typed = () => ({ url: url.trim(), api_key: key.trim() || null });
  const test = () =>
    run(async () => {
      const r = await api(`${path}/test`, { method: 'POST', body: typed() });
      setTestNote(words.answers(r.users));
    });

  const connect = () =>
    run(async () => {
      const r = await api(path, { method: 'PUT', body: typed() });
      setSaved(r);
      setUrl(r.url || '');
      setKey('');
      setOpen(false);
      setNotice(words.connected(r.users));
    });

  const forget = async () => {
    const sure = await ask({
      title: t('Remove {title}?', { title: words.name }),
      body: t("Its address, API key and who's-who choices are forgotten; requests already copied stay."),
      confirm: t('Remove'),
    });
    if (!sure) return;
    run(async () => {
      const r = await api(path, { method: 'DELETE' });
      setSaved(r);
      setUrl('');
      setOpen(false);
      setReport(null);
      setPeople(null);
      setTried(false);
      setCopied(false);
      toast.done(t(words.forgotten));
    });
  };

  const close = () => {
    setUrl(saved?.url || '');
    setKey('');
    setError(null);
    setTestNote(null);
    setOpen(false);
  };
  const edit = () => {
    setError(null);
    setNotice(null);
    setTestNote(null);
    setOpen(true);
  };

  const copy = (dryRun) =>
    run(async () => {
      setReport(null);
      setPeople(null);
      setCopied(false);
      const j = await api(`${path}/import`, { method: 'POST', body: { dry_run: dryRun } });
      follow(j);
    });

  // Send one user's requests to a profile already here (or 0: a new one).
  const pick = (person, profileId) =>
    run(async () => {
      const r = await api(`${path}/matches`, {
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
      setNotice(t('Saved. Do a trial run again to check it before copying.'));
    });

  const going = Boolean(job);

  return (
    <div className="card space-y-3">
      <CardHead title={t(words.title)} badge={saved?.api_key_set && t('Key saved')}
        onEdit={saved?.api_key_set && !open && !going && edit}>
        {t(words.intro)}
      </CardHead>
      {!saved ? (
        error ? <p role="alert" className="text-sm text-red-400">{error}</p> : <LoadingLines />
      ) : (
        <>
          {saved.api_key_set ? (
            <>
              <SavedList rows={[[t('Address'), saved.url], [t('API key'), t(HIDDEN)]]} />
              <div className="flex flex-wrap gap-2">
                <button type="button" className="btn" disabled={busy || going} onClick={() => copy(true)}>{t('Trial run')}</button>
                <button type="button" className="btn" disabled={busy || going || !tried} onClick={() => copy(false)}
                  title={tried ? '' : t('Do a trial run first')}>
                  {t('Copy now')}
                </button>
              </div>
            </>
          ) : (
            <NotSetUp onSetUp={edit} label={t('Set up {title}', { title: words.name })} />
          )}
          {open && (
            <EditDialog title={saved.api_key_set ? t('Edit {title}', { title: words.name }) : t('Set up {title}', { title: words.name })}
              onClose={close} onSave={connect} onTest={test} busy={busy || going}
              canTest={!!url.trim() && (!!key.trim() || saved.api_key_set)}
              canSave={!!url.trim() && (!!key.trim() || saved.api_key_set)}
              onDelete={saved.api_key_set ? forget : null}
              error={error} notice={testNote}>
              <label className="block text-sm">
                <span className="mb-1 block text-zinc-400">{t(words.address)}</span>
                <input className="field" aria-label={t(words.addressLabel)} placeholder={words.placeholder}
                  value={url} onChange={(e) => setUrl(e.target.value)} />
              </label>
              <label className="block text-sm">
                <span className="mb-1 block text-zinc-400">{t(words.key)}</span>
                <input className="field" type="password" autoComplete="off" aria-label={t(words.keyLabel)}
                  placeholder={saved.api_key_set ? t('Saved (paste a new one to change it)') : t('API key')}
                  value={key} onChange={(e) => setKey(e.target.value)} />
              </label>
            </EditDialog>
          )}
          {busy && !going && !open && <p className="text-sm text-zinc-400">{t('Working…')}</p>}
          {going && (
            <p aria-live="polite" aria-label={t('How the run is going')} className="text-sm text-zinc-400">
              {ombiProgress(job)} {t(words.slow)}
            </p>
          )}
          {!open && error && <p role="alert" className="text-sm text-red-400">{error}</p>}
          {notice && <p role="status" className="text-sm text-emerald-400">{notice}</p>}
          {report && (
            <pre aria-label={t('What the copy found')} className="whitespace-pre-wrap rounded-sm bg-zinc-950 p-3 text-xs text-zinc-300">
              {report.join('\n')}
            </pre>
          )}
          {people && people.length > 0 && (
            <div aria-label={t("Who's who")} className="space-y-2 rounded-sm bg-zinc-950 p-3">
              <h3 className="text-sm font-medium">{t("Who's who")}</h3>
              <p className="text-xs text-zinc-400">
                {t(words.whoHelp)}
              </p>
              <ul className="space-y-1">
                {people.map((p) => (
                  <li key={p.ombi_id} className="flex flex-wrap items-center gap-2 text-sm">
                    <span>
                      {p.admin ? t(words.admin, { name: p.ombi_name }) : p.ombi_name}
                    </span>
                    <ArrowRight size={16} aria-hidden="true" className="shrink-0 text-zinc-400" />
                    <select className="field w-auto" aria-label={t('User for {name}', { name: p.ombi_name })}
                      value={String(p.profile_id || 0)} disabled={busy || going}
                      onChange={(e) => pick(p, Number(e.target.value))}>
                      <option value="0">{p.how === 'new' ? t('New user: {name}', { name: p.profile_name }) : t('A new user')}</option>
                      {profiles.map((pr) => (
                        <option key={pr.id} value={String(pr.id)}>{t('{name} (already here)', { name: pr.username })}</option>
                      ))}
                    </select>
                  </li>
                ))}
              </ul>
            </div>
          )}
          {copied && (
            <p className="text-sm">
              {t('Next: {link} for each copied user and pass it on. They choose their own when they first sign in.', {
                link: <Link to="/users" className="text-amber-400 underline">{t('set a first password')}</Link>,
              })}
            </p>
          )}
        </>
      )}
    </div>
  );
}
