import { Fragment, useEffect, useState } from 'react';
import { api } from '../api.js';
import { N, labels, t } from '../i18n.js';
import { whenTime } from '../dates.js';
import { FOUR_K, SEVERAL } from '../servers.js';
import { useConfirm } from '../confirm.js';
import { useToast } from '../toasts.js';
import EditDialog, { FieldGroup } from '../components/EditDialog.jsx';

export const SERVICES = ['radarr', 'sonarr', 'lidarr', 'bindarr', 'arcadarr', 'audiobookshelf', 'bazarr'];
const NAME = {
  radarr: 'Radarr',
  sonarr: 'Sonarr',
  lidarr: 'Lidarr',
  bindarr: 'Bindarr',
  arcadarr: 'Arcadarr',
  audiobookshelf: 'Audiobookshelf',
  bazarr: 'Bazarr',
};
const WHAT = labels({
  radarr: N('movies'),
  sonarr: N('TV shows'),
  lidarr: N('albums'),
  bindarr: N('books'),
  arcadarr: N('games'),
  audiobookshelf: N('podcasts'),
  bazarr: N('subtitles'),
});
const EXAMPLE = {
  radarr: 'http://192.168.1.10:7878',
  sonarr: 'http://192.168.1.10:8989',
  lidarr: 'http://192.168.1.10:8686',
  bindarr: 'http://192.168.1.10:8000',
  arcadarr: 'http://192.168.1.10:6502',
  audiobookshelf: 'http://192.168.1.10:13378',
  bazarr: 'http://192.168.1.10:6767',
};
const WHERE_KEY = labels({
  radarr: N('Its API key is under Settings, General in Radarr.'),
  sonarr: N('Its API key is under Settings, General in Sonarr.'),
  lidarr: N('Its API key is under Settings, General in Lidarr.'),
  bindarr: N('Bindarr picks the folder and quality for ebooks and audiobooks. Its API key is on its Settings page.'),
  arcadarr: N('Arcadarr picks the folder from the platform and never moves files it has. Make it an API key on its Settings page.'),
  audiobookshelf: N('Make its API key in Audiobookshelf under Settings, API Keys, with an admin account. New episodes download on their own.'),
  bazarr: N('Its API key is under Settings, General, Security in Bazarr. Connect Radarr and Sonarr in Bazarr first: subtitles are for what they have.'),
});
const STARTS = labels({ announced: N('Once announced'), inCinemas: N('Once in cinemas'), released: N('Once released') });
// Bindarr, Arcadarr and Bazarr only need an address and key.
const SIMPLE = new Set(['bindarr', 'arcadarr', 'bazarr']);
// How many episodes Audiobookshelf keeps of each podcast, unless changed.
const KEEP_EPISODES = 10;
// Their own folder, profile and tags for anime.
const ANIME = new Set(['radarr', 'sonarr']);

// Radarr's, Sonarr's or Lidarr's servers: each one's card, and buttons to
// add another one (Radarr and Sonarr: a 4K one too). `list` is GET /settings/services' servers for this
// service; `fallback` its one connection (the default), for a server that
// sends no list.
export function ServerCards({ service, list, fallback, onSaved, reach }) {
  const [drafts, setDrafts] = useState([]);
  const saved = list && list.length ? list : [fallback];
  const several = saved.filter(Boolean).length + drafts.length > 1;
  const ready = saved.some((s) => s?.ready);
  const add = (fourK) => setDrafts((d) => [...d, { key: Date.now() + Math.random(), is_4k: fourK }]);
  return (
    <>
      {saved.map((s, i) => (
        <ServiceCard key={s?.id ?? `only-${i}`} service={service} saved={s} onSaved={onSaved} anchor={i === 0 ? service : undefined}
          reach={reach === null ? null : reach?.servers?.[String(s?.id)]}
          server={{ id: s?.id, is_4k: !!s?.is_4k, is_default: !!s?.is_default, several }} />
      ))}
      {drafts.map((d) => (
        <ServiceCard key={d.key} service={service} saved={null}
          server={{ id: null, is_4k: d.is_4k, is_default: false, several: true, isNew: true }}
          onSaved={(name, out, listing) => {
            setDrafts((all) => all.filter((x) => x.key !== d.key));
            onSaved(name, out, listing);
          }}
          onCancelNew={() => setDrafts((all) => all.filter((x) => x.key !== d.key))} />
      ))}
      {ready && (
        <div className="card flex flex-col gap-3">
          <CardHead title={t('More {name} servers', { name: NAME[service] })}>
            {FOUR_K.has(service)
              ? t('A separate {name} for 4K, or another one (for anime, say). Titles any of them has count as on the server.', { name: NAME[service] })
              : t('Another {name}, for a second music library, say. Requests go to the default one unless someone picks another under Request options.', { name: NAME[service] })}
          </CardHead>
          <div className="flex flex-wrap gap-2">
            {FOUR_K.has(service) && (
              <button type="button" className="btn-quiet" onClick={() => add(true)}>{t('Add a 4K {name}', { name: NAME[service] })}</button>
            )}
            <button type="button" className="btn-quiet" onClick={() => add(false)}>{t('Add another {name}', { name: NAME[service] })}</button>
          </div>
        </div>
      )}
    </>
  );
}

export function Badge({ children }) {
  return <span className="ml-1 rounded-sm bg-emerald-900/50 px-2 py-0.5 text-xs text-emerald-300">{children}</span>;
}

// Whether the app answered lately (DESIGN-RULES A3.6, GET /settings/reach):
// green Connected only after a good answer in the last few minutes, red
// with since when, grey while it's being asked. ``reach`` undefined: still
// asking; null: the page couldn't find out, so no pill at all.
const DOWN = {
  unreachable: N("Can't reach {name} since {time}"),
  key: N('API key turned down since {time}'),
  error: N('Errors since {time}'),
  address: N('Wrong address since {time}'),
};

export function ReachPill({ reach, name }) {
  if (reach === null) return null;
  const base = 'ml-1 inline-flex items-center gap-1 rounded-sm px-2 py-0.5 text-xs';
  if (reach?.state === 'ok') return <span className={`${base} bg-emerald-900/50 text-emerald-300`}>{t('Connected')}</span>;
  if (reach?.state === 'down') {
    const time = reach.since ? whenTime(reach.since) : '';
    return <span className={`${base} bg-red-950/60 text-red-300`}>{t(DOWN[reach.why] || DOWN.unreachable, { name, time })}</span>;
  }
  return <span className={`${base} bg-zinc-800 text-zinc-400`}>{t('Checking…')}</span>;
}

// Saved keys and passwords are never sent back to the page; this is all
// it shows of them. Shown with t(HIDDEN).
export const HIDDEN = N('Saved (hidden)');

// A card with nothing saved yet (DESIGN-RULES A3.3): grey, never red, with
// the button that sets it up. ``label`` names the button for screen
// readers when it only says Set up.
export function NotSetUp({ onSetUp, label, action, busy = false, children }) {
  return (
    <div data-card-body className="flex flex-1 flex-col items-start gap-3 rounded-sm bg-zinc-950/60 p-3 text-sm text-zinc-400">
      <p>{children || t('Not set up yet.')}</p>
      <button type="button" className="btn" disabled={busy} aria-label={action ? undefined : label} onClick={onSetUp}>
        {action || t('Set up')}
      </button>
    </div>
  );
}

// What's saved, read-only. Changing it takes the Edit button and its
// window, so nothing changes by a stray tap. The box fills what's left of its card.
export function SavedList({ rows }) {
  return (
    <div className="flex-1 rounded-sm bg-zinc-950/60">
      {/* The value keeps at least 8rem (or half a narrow card): a long label
          (Portuguese, German) wraps first, a long German word with a hyphen. */}
      <dl data-card-body className="grid grid-cols-[auto_minmax(min(8rem,50%),1fr)] gap-x-4 gap-y-1 p-3 text-sm">
        {rows.filter(Boolean).map(([label, value]) => (
          <Fragment key={label}>
            <dt className="hyphens-auto text-zinc-400">{label}</dt>
            <dd className="break-words">{value}</dd>
          </Fragment>
        ))}
      </dl>
    </div>
  );
}

// What's under a card's title row. In a grid with useEvenCards every card
// has the same room for it.
export function CardBody({ children }) {
  return <div className="flex flex-1 flex-col gap-3 lg:min-h-(--card-body)">{children}</div>;
}

// A card's title row: the name, its badge, and the Edit button that opens
// its window.
export function CardHead({ title, badge, pill, onEdit, children }) {
  return (
    <div className="lg:min-h-(--card-head)">
      <div data-card-head className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 className="text-lg font-medium">
            {title}
            {pill && <> {pill}</>}
            {badge && <> <Badge>{badge}</Badge></>}
          </h2>
          {children && <p className="mt-1 text-sm text-zinc-400">{children}</p>}
        </div>
        {onEdit && (
          <button type="button" className="btn-quiet shrink-0" aria-label={t('Edit {title}', { title })} onClick={onEdit}>
            {t('Edit')}
          </button>
        )}
      </div>
    </div>
  );
}

// One app's connection. For Radarr and Sonarr, `server` says which of
// their servers it is ({id, is_4k, is_default, several, isNew}).
// ``anchor``: the card's id, so a link such as Connect Lidarr
// (/settings/connections#lidarr) lands on it.
export default function ServiceCard({ service, saved, onSaved, server = null, onCancelNew = null, anchor, reach }) {
  const ask = useConfirm();
  const toast = useToast();
  const [name, setName] = useState(saved?.name || '');
  const [fourK, setFourK] = useState(!!server?.is_4k);
  const [url, setUrl] = useState(saved?.url || '');
  const [key, setKey] = useState('');
  const [options, setOptions] = useState(null);
  const [root, setRoot] = useState(saved?.root_folder || '');
  const [profile, setProfile] = useState(saved?.quality_profile_id ? String(saved.quality_profile_id) : '');
  const [kinds, setKinds] = useState(saved?.metadata_profile_id ? String(saved.metadata_profile_id) : '');
  const [availability, setAvailability] = useState(saved?.minimum_availability || 'released');
  const [animeRoot, setAnimeRoot] = useState(saved?.anime_root_folder || '');
  const [animeProfile, setAnimeProfile] = useState(
    saved?.anime_quality_profile_id ? String(saved.anime_quality_profile_id) : '',
  );
  const [animeTags, setAnimeTags] = useState((saved?.anime_tags || []).join(', '));
  const [tags, setTags] = useState((saved?.tags || []).join(', '));
  const [tagAsker, setTagAsker] = useState(!!saved?.tag_requester);
  // Audiobookshelf: its podcast library, the folder in it, and how many episodes to keep.
  const [library, setLibrary] = useState(saved?.library_id || '');
  const [folder, setFolder] = useState(saved?.folder_id || '');
  const [keep, setKeep] = useState(String(saved?.keep_episodes ?? KEEP_EPISODES));
  // The edit window: open at once for a server being added.
  const [open, setOpen] = useState(!!server?.isNew);
  // Profile names for connections saved before Requestarr kept them.
  const [names, setNames] = useState({});
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);
  const simple = SIMPLE.has(service);
  const shelf = service === 'audiobookshelf';
  // Radarr, Sonarr and Lidarr: a folder and a quality profile.
  const arr = !simple && !shelf;
  // A saved server of several, or a new one: it has a name and can be 4K.
  const named = Boolean(server && (server.several || server.isNew));
  const title = server?.isNew
    ? fourK
      ? t('New 4K {name}', { name: NAME[service] })
      : t('New {name}', { name: NAME[service] })
    : (named && saved?.name) || NAME[service];
  const label = named && !server?.isNew ? title : NAME[service];
  const savedFourK = !!server?.is_4k;
  const ready = !!saved?.ready;

  const reset = () => {
    setName(saved?.name || '');
    setFourK(savedFourK);
    setUrl(saved?.url || '');
    setKey('');
    setOptions(null);
    setRoot(saved?.root_folder || '');
    setProfile(saved?.quality_profile_id ? String(saved.quality_profile_id) : '');
    setKinds(saved?.metadata_profile_id ? String(saved.metadata_profile_id) : '');
    setAvailability(saved?.minimum_availability || 'released');
    setAnimeRoot(saved?.anime_root_folder || '');
    setAnimeProfile(saved?.anime_quality_profile_id ? String(saved.anime_quality_profile_id) : '');
    setAnimeTags((saved?.anime_tags || []).join(', '));
    setTags((saved?.tags || []).join(', '));
    setTagAsker(!!saved?.tag_requester);
    setLibrary(saved?.library_id || '');
    setFolder(saved?.folder_id || '');
    setKeep(String(saved?.keep_episodes ?? KEEP_EPISODES));
  };

  useEffect(reset, [saved, savedFourK]);

  const missingName = Boolean(
    arr && ready && !open &&
    ((saved.quality_profile_id && !saved.quality_profile_name) ||
      (saved.anime_quality_profile_id && !saved.anime_quality_profile_name)),
  );

  const several = !!server?.several;
  const anime = ANIME.has(service);
  const sameAsOthers = service === 'radarr' ? t('Same as other movies') : t('Same as other TV');
  useEffect(() => {
    if (!missingName) return undefined;
    let live = true;
    api(`/settings/services/${service}/test`, {
      method: 'POST',
      body: saved.id && several ? { url: saved.url, api_key: null, server_id: saved.id } : { url: saved.url, api_key: null },
    })
      .then((o) => live && setNames(Object.fromEntries(o.quality_profiles.map((p) => [p.id, p.name]))))
      .catch(() => {});
    return () => {
      live = false;
    };
  }, [missingName, service, saved, several]);

  const profileName = (id, name) => name || names[id] || t('Profile {id}', { id });

  // Test checks what's typed, and fills the folder and profile lists.
  const test = async () => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const body = { url, api_key: key || null };
      if (saved?.id && server?.several) body.server_id = saved.id;
      const o = await api(`/settings/services/${service}/test`, { method: 'POST', body });
      setOptions(o);
      if (!root && o.root_folders[0]) setRoot(o.root_folders[0].path);
      if (!profile && o.quality_profiles[0]) setProfile(String(o.quality_profiles[0].id));
      if (service === 'lidarr' && !kinds && o.metadata_profiles?.[0]) setKinds(String(o.metadata_profiles[0].id));
      if (shelf) {
        // Keep what's picked while Audiobookshelf still has it, else its first podcast library and folder.
        const lib = o.libraries?.find((l) => l.id === library) || o.libraries?.[0];
        setLibrary(lib?.id || '');
        if (!lib?.folders.some((f) => f.id === folder)) setFolder(lib?.folders[0]?.id || '');
      }
      setNotice(
        o.version
          ? t('Connected to {name} {version}.', { name: NAME[service], version: o.version })
          : t('Connected to {name}.', { name: NAME[service] }),
      );
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const done = () => {
    setKey('');
    setError(null);
    setNotice(null);
    setOpen(false);
    toast.done(t('Saved.'));
  };

  const save = async () => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const body = simple
        ? { url, api_key: key || null }
        : shelf
          ? { url, api_key: key || null, library_id: library, folder_id: folder, keep_episodes: Number(keep) }
          : { url, api_key: key || null, root_folder: root, quality_profile_id: Number(profile) };
      if (service === 'radarr') body.minimum_availability = availability;
      if (service === 'lidarr') body.metadata_profile_id = Number(kinds);
      if (anime) {
        body.anime_root_folder = animeRoot || null;
        body.anime_quality_profile_id = animeProfile ? Number(animeProfile) : null;
        body.anime_tags = animeTags.split(',').map((x) => x.trim()).filter(Boolean);
      }
      if (SEVERAL.has(service)) {
        body.tags = tags.split(',').map((x) => x.trim()).filter(Boolean);
        body.tag_requester = tagAsker;
      }
      if (named) {
        body.name = name.trim() || title;
        if (FOUR_K.has(service)) body.is_4k = fourK;
      }
      if (server?.isNew) {
        const listing = await api(`/settings/servers/${service}`, { method: 'POST', body });
        toast.done(t('Saved.'));
        onSaved(service, null, listing);
        return;
      }
      if (named && saved?.id) {
        const listing = await api(`/settings/servers/${saved.id}`, { method: 'PUT', body });
        done();
        onSaved(service, null, listing);
        return;
      }
      const out = await api(`/settings/services/${service}`, { method: 'PUT', body });
      if (out.ready) done();
      else {
        setKey('');
        setNotice(t('Saved.'));
      }
      onSaved(service, out);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const close = () => {
    if (server?.isNew) {
      onCancelNew?.();
      return;
    }
    reset();
    setError(null);
    setNotice(null);
    setOpen(false);
  };

  const serverAction = async (path, method) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const listing = await api(path, { method });
      onSaved(service, null, listing);
      return true;
    } catch (err) {
      setError(err.message);
      return false;
    } finally {
      setBusy(false);
    }
  };

  const remove = async () => {
    const body = fourK
      ? t('Nothing in {name} changes; its routing rules are removed, and its requests are followed on the default 4K {name} from now on.', { name: NAME[service] })
      : t('Nothing in {name} changes; its routing rules are removed, and its requests are followed on the default {name} from now on.', { name: NAME[service] });
    if (!(await ask({ title: t('Remove {title}?', { title }), body, confirm: t('Remove') }))) return;
    if (await serverAction(`/settings/servers/${saved.id}`, 'DELETE')) toast.done(t('{title} is removed.', { title }));
  };

  const edit = () => {
    setError(null);
    setNotice(null);
    setOpen(true);
  };

  const folders = options ? options.root_folders.map((f) => f.path) : saved?.root_folder ? [saved.root_folder] : [];
  const profiles = options ? options.quality_profiles : [];
  const releaseKinds = options?.metadata_profiles || [];
  // Audiobookshelf's podcast libraries: from Test, or what's saved.
  const libraries = options?.libraries
    || (saved?.library_id
      ? [{ id: saved.library_id, name: saved.library_name, folders: [{ id: saved.folder_id, path: saved.folder_path }] }]
      : []);
  const libraryFolders = libraries.find((l) => l.id === library)?.folders || [];
  const keepOk = /^\d{1,4}$/.test(keep) && Number(keep) <= 1000;
  const lidarr = service === 'lidarr';
  const badge = [
    server?.is_4k && '4K',
    server?.several && server?.is_default && ready && t('Default'),
  ].filter(Boolean).join(' · ');
  const what = server?.is_4k || (server?.isNew && fourK)
    ? t('Movies and shows asked for in 4K go to the default 4K {name}.', { name: NAME[service] })
    : named && !server?.is_default
      ? lidarr
        // Only the default Lidarr's albums show as on the server.
        ? t('New requests go to the default {name} unless someone picks this one under Request options.', { name: NAME[service] })
        : t('New requests go to the default {name}; what this one has counts as on the server.', { name: NAME[service] })
      : named
        ? t('Requested {what} go to the default {name}.', { what: WHAT[service], name: NAME[service] })
        : t('Requested {what} go to {name}.', { what: WHAT[service], name: NAME[service] });
  const canSave = simple
    ? !!url
    : shelf
      ? !!(url && library && folder && keepOk)
      : !!(url && root && profile && (!lidarr || kinds));

  const dialog = open && (
    <EditDialog
      title={server?.isNew ? title : ready ? t('Edit {title}', { title }) : t('Set up {title}', { title })}
      onClose={close} onSave={save} onTest={test} canTest={!!url} canSave={canSave} busy={busy}
      onDelete={named && saved?.id ? remove : null}
      error={error} notice={notice}>
      <FieldGroup title={t('Connection')}>
        <p className="text-sm text-zinc-400">{WHERE_KEY[service]}</p>
        {named && (
          <>
            <input className="field" aria-label={t('{label} name', { label })} placeholder={`${NAME[service]}${fourK ? ' 4K' : ''}`}
              maxLength={40} value={name} onChange={(e) => setName(e.target.value)} />
            {FOUR_K.has(service) && (
              <label className="flex items-center gap-2 text-sm">
                <input type="checkbox" checked={fourK} onChange={(e) => setFourK(e.target.checked)} />
                {t('For 4K requests (only those)')}
              </label>
            )}
          </>
        )}
        <input className="field" placeholder={EXAMPLE[service]} aria-label={t('{label} address', { label })} value={url}
          data-autofocus={named ? undefined : true} onChange={(e) => setUrl(e.target.value)} />
        <input className="field" type="password" autoComplete="off" aria-label={t('{label} API key', { label })}
          placeholder={saved?.api_key_set ? t('API key saved (paste a new one to change it)') : t('API key')}
          value={key} onChange={(e) => setKey(e.target.value)} />
        {arr && !options && !ready && (
          <p className="text-sm text-zinc-400">{t('Press Test to load its folders and quality profiles.')}</p>
        )}
        {shelf && !options && !ready && (
          <p className="text-sm text-zinc-400">{t('Press Test to load its podcast libraries.')}</p>
        )}
      </FieldGroup>
      {shelf && (options || ready) && (
        <FieldGroup title={t('Where new {what} go', { what: WHAT[service] })}>
          <label className="block text-sm">
            <span className="mb-1 block text-zinc-400">{t('Podcast library')}</span>
            <select className="field" aria-label={t('{label} podcast library', { label })} value={library}
              onChange={(e) => {
                setLibrary(e.target.value);
                setFolder(libraries.find((l) => l.id === e.target.value)?.folders[0]?.id || '');
              }}>
              {libraries.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}
            </select>
          </label>
          <label className="block text-sm">
            <span className="mb-1 block text-zinc-400">{t('Folder for new {what}', { what: WHAT[service] })}</span>
            <select className="field" aria-label={t('{label} folder', { label })} value={folder} onChange={(e) => setFolder(e.target.value)}>
              {libraryFolders.map((f) => <option key={f.id} value={f.id}>{f.path}</option>)}
            </select>
          </label>
          <label className="block text-sm">
            <span className="mb-1 block text-zinc-400">{t('Episodes to keep of each podcast (0 keeps them all)')}</span>
            <input className="field" inputMode="numeric" aria-label={t('{label} episodes to keep', { label })}
              aria-invalid={!keepOk} aria-describedby={keepOk ? undefined : 'keep-episodes-wrong'}
              value={keep} onChange={(e) => setKeep(e.target.value.trim())} />
          </label>
          {!keepOk && (
            <p id="keep-episodes-wrong" className="text-sm text-red-400">
              {t('Type a whole number from 0 to 1000.')}
            </p>
          )}
          <p className="text-sm text-zinc-400">
            {t('The newest 3 episodes download once a podcast is approved (fewer if it keeps fewer); new ones come on their own after that.')}
          </p>
        </FieldGroup>
      )}
      {arr && (options || ready) && (
        <FieldGroup title={t('Where new {what} go', { what: WHAT[service] })}>
          <label className="block text-sm">
            <span className="mb-1 block text-zinc-400">{t('Folder for new {what}', { what: WHAT[service] })}</span>
            <select className="field" aria-label={t('{label} folder', { label })} value={root} onChange={(e) => setRoot(e.target.value)}>
              {folders.map((p) => <option key={p} value={p}>{p}</option>)}
            </select>
          </label>
          <label className="block text-sm">
            <span className="mb-1 block text-zinc-400">{t('Quality profile')}</span>
            <select className="field" aria-label={t('{label} quality profile', { label })} value={profile} onChange={(e) => setProfile(e.target.value)}>
              {profiles.length === 0 && profile && (
                <option value={profile}>{profileName(Number(profile), saved?.quality_profile_name)}</option>
              )}
              {profiles.map((p) => <option key={p.id} value={String(p.id)}>{p.name}</option>)}
            </select>
          </label>
          {lidarr && (
            <label className="block text-sm">
              <span className="mb-1 block text-zinc-400">{t('Metadata profile (which release types count: albums, EPs, singles…)')}</span>
              <select className="field" aria-label={t('{label} metadata profile', { label })} value={kinds} onChange={(e) => setKinds(e.target.value)}>
                {releaseKinds.length === 0 && kinds && (
                  <option value={kinds}>{saved?.metadata_profile_name || t('Profile {id}', { id: kinds })}</option>
                )}
                {releaseKinds.map((p) => <option key={p.id} value={String(p.id)}>{p.name}</option>)}
              </select>
            </label>
          )}
          {anime && (
            <div className="grid gap-3 sm:grid-cols-2">
              <label className="block text-sm">
                <span className="mb-1 block text-zinc-400">{t('Folder for anime')}</span>
                <select className="field" aria-label={t('{label} anime folder', { label })} value={animeRoot} onChange={(e) => setAnimeRoot(e.target.value)}>
                  <option value="">{sameAsOthers}</option>
                  {(folders.includes(animeRoot) || !animeRoot ? folders : [...folders, animeRoot]).map((p) => (
                    <option key={p} value={p}>{p}</option>
                  ))}
                </select>
              </label>
              <label className="block text-sm">
                <span className="mb-1 block text-zinc-400">{t('Quality profile for anime')}</span>
                <select className="field" aria-label={t('{label} anime quality profile', { label })} value={animeProfile} onChange={(e) => setAnimeProfile(e.target.value)}>
                  <option value="">{sameAsOthers}</option>
                  {profiles.length === 0 && animeProfile && (
                    <option value={animeProfile}>
                      {profileName(Number(animeProfile), saved?.anime_quality_profile_name)}
                    </option>
                  )}
                  {profiles.map((p) => <option key={p.id} value={String(p.id)}>{p.name}</option>)}
                </select>
              </label>
            </div>
          )}
          {service === 'radarr' && (
            <label className="block text-sm">
              <span className="mb-1 block text-zinc-400">{t('Start looking once a movie is')}</span>
              <select className="field" aria-label={t('Minimum availability')} value={availability} onChange={(e) => setAvailability(e.target.value)}>
                <option value="announced">{t('Announced')}</option>
                <option value="inCinemas">{t('In cinemas')}</option>
                <option value="released">{t('Released')}</option>
              </select>
            </label>
          )}
        </FieldGroup>
      )}
      {SEVERAL.has(service) && (options || ready) && (
        <FieldGroup title={t('Tags')}>
          <label className="block text-sm">
            <span className="mb-1 block text-zinc-400">{t('Tags for everything sent here (with commas)')}</span>
            <input className="field" aria-label={t('{label} tags', { label })} placeholder={t('Like requested, family')}
              value={tags} onChange={(e) => setTags(e.target.value)} />
          </label>
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={tagAsker} onChange={(e) => setTagAsker(e.target.checked)} />
            {t('Also tag who asked (like 7-mom)')}
          </label>
          {anime && (
            <label className="block text-sm">
              <span className="mb-1 block text-zinc-400">{t('More tags for anime (with commas)')}</span>
              <input className="field" aria-label={t('{label} anime tags', { label })} placeholder={t('Like anime')}
                value={animeTags} onChange={(e) => setAnimeTags(e.target.value)} />
            </label>
          )}
        </FieldGroup>
      )}
    </EditDialog>
  );

  // A server being added is only its window until it's saved.
  if (server?.isNew) return dialog;

  return (
    <div id={anchor} className={`card flex scroll-mt-20 flex-col gap-3 md:scroll-mt-6${ready && reach?.state === 'down' ? ' border-red-500/60' : ''}`}>
      <CardHead title={title} badge={badge} pill={ready && <ReachPill reach={reach} name={NAME[service]} />} onEdit={ready && !open && edit}>
        {SEVERAL.has(service)
          ? `${what} `
          : `${t('Requested {what} go to {name}.', { what: WHAT[service], name: NAME[service] })} `}
        {WHERE_KEY[service]}
      </CardHead>
      <CardBody>
        {ready ? (
          <SavedList
            rows={[
              [t('Address'), saved.url],
              [t('API key'), saved.api_key_set ? t(HIDDEN) : t('Not set')],
              arr && [t('Folder'), saved.root_folder],
              arr && [t('Quality'), profileName(saved.quality_profile_id, saved.quality_profile_name)],
              shelf && [t('Podcast library'), saved.library_name || saved.library_id],
              shelf && [t('Folder'), saved.folder_path],
              shelf && [
                t('Episodes kept'),
                saved.keep_episodes === 0 ? t('All of them') : String(saved.keep_episodes ?? KEEP_EPISODES),
              ],
              lidarr && [t('Release types'), saved.metadata_profile_name || t('Profile {id}', { id: saved.metadata_profile_id })],
              service === 'radarr' && [t('Starts looking'), STARTS[saved.minimum_availability] || STARTS.released],
              anime && [t('Anime folder'), saved.anime_root_folder || sameAsOthers],
              anime && [
                t('Anime quality'),
                saved.anime_quality_profile_id
                  ? profileName(saved.anime_quality_profile_id, saved.anime_quality_profile_name)
                  : sameAsOthers,
              ],
              SEVERAL.has(service) && [
                t('Tags'),
                [...(saved.tags || []), ...(saved.tag_requester ? [t('who asked')] : [])].join(', ') || t('None'),
              ],
              anime && (saved.anime_tags || []).length > 0 && [t('Anime tags'), saved.anime_tags.join(', ')],
            ]}
          />
        ) : (
          <NotSetUp onSetUp={edit} label={t('Set up {title}', { title })} />
        )}
        {named && saved?.id && !server.is_default && (
          <div className="flex flex-wrap gap-2">
            <button type="button" className="btn-quiet" disabled={busy}
              onClick={() => serverAction(`/settings/servers/${saved.id}/default`, 'POST')}>
              {server.is_4k ? t('Make it the default for 4K') : t('Make it the default')}
            </button>
          </div>
        )}
        {!open && error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      </CardBody>
      {dialog}
    </div>
  );
}
