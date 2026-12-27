import { Fragment, useEffect, useRef, useState } from 'react';
import { api } from '../api.js';

export const SERVICES = ['radarr', 'sonarr', 'bindarr', 'arcadarr'];
const NAME = { radarr: 'Radarr', sonarr: 'Sonarr', bindarr: 'Bindarr', arcadarr: 'Arcadarr' };
const WHAT = { radarr: 'movies', sonarr: 'TV shows', bindarr: 'books', arcadarr: 'games' };
const EXAMPLE = {
  radarr: 'http://192.168.1.10:7878',
  sonarr: 'http://192.168.1.10:8989',
  bindarr: 'http://192.168.1.10:8787',
  arcadarr: 'http://192.168.1.10:8789',
};
const WHERE_KEY = {
  radarr: 'Its API key is under Settings, General in Radarr.',
  sonarr: 'Its API key is under Settings, General in Sonarr.',
  bindarr: 'Bindarr picks the folder and quality for ebooks and audiobooks. Its API key is on its Settings page.',
  arcadarr: 'Arcadarr picks the folder from the platform and never moves files it has. Make it an API key on its Settings page.',
};
const STARTS = { announced: 'Once announced', inCinemas: 'Once in cinemas', released: 'Once released' };
// Bindarr and Arcadarr only need an address and key.
const SIMPLE = new Set(['bindarr', 'arcadarr']);

export function Badge({ children }) {
  return <span className="ml-1 rounded-sm bg-emerald-900/50 px-2 py-0.5 text-xs text-emerald-300">{children}</span>;
}

// Saved keys and passwords are never sent back to the page; this is all
// it shows of them.
export const HIDDEN = 'Saved (hidden)';

// A ref for the first field of a card's form: it gets focus when Edit opens
// the form (not when a card that was never saved first shows it).
export function useFocusOnEdit(editing) {
  const ref = useRef(null);
  const was = useRef(editing);
  useEffect(() => {
    if (editing && !was.current) ref.current?.focus();
    was.current = editing;
  }, [editing]);
  return ref;
}

// What's saved, read-only. Changing it takes the Edit button, so nothing
// changes by a stray tap. The box fills what's left of its card.
export function SavedList({ rows }) {
  return (
    <div className="flex-1 rounded-sm bg-zinc-950/60">
      <dl data-card-body className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1 p-3 text-sm">
        {rows.filter(Boolean).map(([label, value]) => (
          <Fragment key={label}>
            <dt className="text-zinc-400">{label}</dt>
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

// A card's title row: the name, its badge, and the Edit button while it shows
// what's saved.
export function CardHead({ title, badge, onEdit, children }) {
  return (
    <div className="lg:min-h-(--card-head)">
      <div data-card-head className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 className="text-lg font-medium">
            {title}
            {badge && <> <Badge>{badge}</Badge></>}
          </h2>
          {children && <p className="mt-1 text-sm text-zinc-400">{children}</p>}
        </div>
        {onEdit && (
          <button type="button" className="btn-quiet shrink-0" aria-label={`Edit ${title}`} onClick={onEdit}>
            Edit
          </button>
        )}
      </div>
    </div>
  );
}

export default function ServiceCard({ service, saved, onSaved }) {
  const [url, setUrl] = useState(saved?.url || '');
  const [key, setKey] = useState('');
  const [options, setOptions] = useState(null);
  const [root, setRoot] = useState(saved?.root_folder || '');
  const [profile, setProfile] = useState(saved?.quality_profile_id ? String(saved.quality_profile_id) : '');
  const [availability, setAvailability] = useState(saved?.minimum_availability || 'released');
  const [animeRoot, setAnimeRoot] = useState(saved?.anime_root_folder || '');
  const [animeProfile, setAnimeProfile] = useState(
    saved?.anime_quality_profile_id ? String(saved.anime_quality_profile_id) : '',
  );
  const [editing, setEditing] = useState(!saved?.ready);
  const first = useFocusOnEdit(editing);
  // Profile names for connections saved before Requestarr kept them.
  const [names, setNames] = useState({});
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);
  const simple = SIMPLE.has(service);

  const reset = () => {
    setUrl(saved?.url || '');
    setKey('');
    setOptions(null);
    setRoot(saved?.root_folder || '');
    setProfile(saved?.quality_profile_id ? String(saved.quality_profile_id) : '');
    setAvailability(saved?.minimum_availability || 'released');
    setAnimeRoot(saved?.anime_root_folder || '');
    setAnimeProfile(saved?.anime_quality_profile_id ? String(saved.anime_quality_profile_id) : '');
  };

  useEffect(reset, [saved]);

  const missingName = Boolean(
    !simple && saved?.ready && !editing &&
    ((saved.quality_profile_id && !saved.quality_profile_name) ||
      (saved.anime_quality_profile_id && !saved.anime_quality_profile_name)),
  );

  useEffect(() => {
    if (!missingName) return undefined;
    let live = true;
    api(`/settings/services/${service}/test`, { method: 'POST', body: { url: saved.url, api_key: null } })
      .then((o) => live && setNames(Object.fromEntries(o.quality_profiles.map((p) => [p.id, p.name]))))
      .catch(() => {});
    return () => {
      live = false;
    };
  }, [missingName, service, saved]);

  const profileName = (id, name) => name || names[id] || `Profile ${id}`;

  const test = async () => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const o = await api(`/settings/services/${service}/test`, { method: 'POST', body: { url, api_key: key || null } });
      setOptions(o);
      if (!root && o.root_folders[0]) setRoot(o.root_folders[0].path);
      if (!profile && o.quality_profiles[0]) setProfile(String(o.quality_profiles[0].id));
      setNotice(o.version ? `Connected to ${NAME[service]} ${o.version}.` : `Connected to ${NAME[service]}.`);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const save = async () => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const body = simple
        ? { url, api_key: key || null }
        : { url, api_key: key || null, root_folder: root, quality_profile_id: Number(profile) };
      if (service === 'radarr') body.minimum_availability = availability;
      if (service === 'sonarr') {
        body.anime_root_folder = animeRoot || null;
        body.anime_quality_profile_id = animeProfile ? Number(animeProfile) : null;
      }
      const out = await api(`/settings/services/${service}`, { method: 'PUT', body });
      setKey('');
      setNotice('Saved.');
      if (out.ready) setEditing(false);
      onSaved(service, out);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const cancel = () => {
    reset();
    setError(null);
    setNotice(null);
    setEditing(false);
  };

  const edit = () => {
    setNotice(null);
    setEditing(true);
  };

  const folders = options ? options.root_folders.map((f) => f.path) : saved?.root_folder ? [saved.root_folder] : [];
  const profiles = options ? options.quality_profiles : [];
  const cancelButton = saved?.ready && (
    <button type="button" className="btn-quiet" disabled={busy} onClick={cancel}>Cancel</button>
  );

  return (
    <div className="card flex flex-col gap-3">
      <CardHead title={NAME[service]} badge={saved?.ready && 'Connected'} onEdit={!editing && edit}>
        Requested {WHAT[service]} go to {NAME[service]}. {WHERE_KEY[service]}
      </CardHead>
      <CardBody>
        {!editing ? (
          <SavedList
            rows={[
              ['Address', saved.url],
              ['API key', saved.api_key_set ? HIDDEN : 'Not set'],
              !simple && ['Folder', saved.root_folder],
              !simple && ['Quality', profileName(saved.quality_profile_id, saved.quality_profile_name)],
              service === 'radarr' && ['Starts looking', STARTS[saved.minimum_availability] || STARTS.released],
              service === 'sonarr' && ['Anime folder', saved.anime_root_folder || 'Same as other TV'],
              service === 'sonarr' && [
                'Anime quality',
                saved.anime_quality_profile_id
                  ? profileName(saved.anime_quality_profile_id, saved.anime_quality_profile_name)
                  : 'Same as other TV',
              ],
            ]}
          />
        ) : (
          <>
            <input ref={first} className="field" placeholder={EXAMPLE[service]} aria-label={`${NAME[service]} address`} value={url}
              onChange={(e) => setUrl(e.target.value)} />
            <input className="field" type="password" autoComplete="off" aria-label={`${NAME[service]} API key`}
              placeholder={saved?.api_key_set ? 'API key saved (paste a new one to change it)' : 'API key'}
              value={key} onChange={(e) => setKey(e.target.value)} />
            {simple ? (
              <div className="flex flex-wrap gap-2">
                <button type="button" className="btn-quiet" disabled={busy || !url} onClick={test}>Test</button>
                <button type="button" className="btn" disabled={busy || !url} onClick={save}>Save</button>
                {cancelButton}
              </div>
            ) : (
              <button type="button" className="btn-quiet self-start" disabled={busy || !url} onClick={test}>
                Test and load folders
              </button>
            )}
            {!simple && (options || saved?.ready) && (
              <div className="space-y-3">
                <label className="block text-sm">
                  <span className="mb-1 block text-zinc-400">Folder for new {WHAT[service]}</span>
                  <select className="field" aria-label={`${NAME[service]} folder`} value={root} onChange={(e) => setRoot(e.target.value)}>
                    {folders.map((p) => <option key={p} value={p}>{p}</option>)}
                  </select>
                </label>
                <label className="block text-sm">
                  <span className="mb-1 block text-zinc-400">Quality profile</span>
                  <select className="field" aria-label={`${NAME[service]} quality profile`} value={profile} onChange={(e) => setProfile(e.target.value)}>
                    {profiles.length === 0 && profile && (
                      <option value={profile}>{profileName(Number(profile), saved?.quality_profile_name)}</option>
                    )}
                    {profiles.map((p) => <option key={p.id} value={String(p.id)}>{p.name}</option>)}
                  </select>
                </label>
                {service === 'sonarr' && (
                  <div className="grid gap-3 sm:grid-cols-2">
                    <label className="block text-sm">
                      <span className="mb-1 block text-zinc-400">Folder for anime</span>
                      <select className="field" aria-label="Sonarr anime folder" value={animeRoot} onChange={(e) => setAnimeRoot(e.target.value)}>
                        <option value="">Same as other TV</option>
                        {(folders.includes(animeRoot) || !animeRoot ? folders : [...folders, animeRoot]).map((p) => (
                          <option key={p} value={p}>{p}</option>
                        ))}
                      </select>
                    </label>
                    <label className="block text-sm">
                      <span className="mb-1 block text-zinc-400">Quality profile for anime</span>
                      <select className="field" aria-label="Sonarr anime quality profile" value={animeProfile} onChange={(e) => setAnimeProfile(e.target.value)}>
                        <option value="">Same as other TV</option>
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
                    <span className="mb-1 block text-zinc-400">Start looking once a movie is</span>
                    <select className="field" aria-label="Minimum availability" value={availability} onChange={(e) => setAvailability(e.target.value)}>
                      <option value="announced">Announced</option>
                      <option value="inCinemas">In cinemas</option>
                      <option value="released">Released</option>
                    </select>
                  </label>
                )}
                <div className="flex flex-wrap gap-2">
                  <button type="button" className="btn" disabled={busy || !url || !root || !profile} onClick={save}>Save</button>
                  {cancelButton}
                </div>
              </div>
            )}
          </>
        )}
        {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
        {notice && <p role="status" className="text-sm text-emerald-400">{notice}</p>}
      </CardBody>
    </div>
  );
}
