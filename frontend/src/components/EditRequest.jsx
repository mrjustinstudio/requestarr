import { useEffect, useState } from 'react';
import { api } from '../api.js';
import { t } from '../i18n.js';
import { LoadingLines } from './PageStates.jsx';

// Change a request that waits: its seasons (or, for single episodes, which
// episodes), and for admins and request managers Radarr's or Sonarr's
// quality profile and folder for this one request. Seasons and episodes on
// the server or in someone else's request can't be ticked.
export default function EditRequest({ r, onDone, onCancel }) {
  const [choices, setChoices] = useState(null);
  const [seasons, setSeasons] = useState([]);
  // {season: [episode numbers]}
  const [episodes, setEpisodes] = useState({});
  const [profile, setProfile] = useState('');
  const [folder, setFolder] = useState('');
  // The Radarr or Sonarr ('' : the rules, or the default one, decide).
  const [server, setServer] = useState('');
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let live = true;
    api(`/requests/${r.id}/edit`)
      .then((c) => {
        if (!live) return;
        setChoices(c);
        setSeasons((c.seasons || []).filter((s) => s.chosen).map((s) => s.number));
        setEpisodes(Object.fromEntries((c.episodes || []).map((s) => [s.season, s.episodes.filter((e) => e.chosen).map((e) => e.episode)])));
        setProfile(c.quality_profile_id == null ? '' : String(c.quality_profile_id));
        setFolder(c.root_folder || '');
        setServer(c.server_id == null ? '' : String(c.server_id));
      })
      .catch((err) => live && setError(err.message));
    return () => {
      live = false;
    };
  }, [r.id]);

  const manage = choices && Array.isArray(choices.quality_profiles);
  const startServer = choices?.server_id == null ? '' : String(choices.server_id);
  // Another server has its own profiles and folders: pick them after saving.
  const moved = manage && server !== startServer;

  const save = async () => {
    setBusy(true);
    setError(null);
    const body = {};
    if (choices.seasons) body.seasons = seasons;
    if (choices.episodes) body.episodes = Object.fromEntries(Object.entries(episodes).filter(([, eps]) => eps.length));
    if (moved) {
      body.server_id = server === '' ? null : Number(server);
      body.quality_profile_id = null;
      body.root_folder = null;
    } else if (manage) {
      body.quality_profile_id = profile === '' ? null : Number(profile);
      body.root_folder = folder || null;
    }
    try {
      await api(`/requests/${r.id}`, { method: 'PATCH', body });
      onDone();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const tick = (n) => (e) => setSeasons(e.target.checked ? [...seasons, n].sort((a, b) => a - b) : seasons.filter((x) => x !== n));
  const settingsName = (id) => choices.quality_profiles.find((p) => p.id === id)?.name;
  const tickEpisode = (season, n) => (e) => setEpisodes((all) => {
    const now = all[season] || [];
    return { ...all, [season]: e.target.checked ? [...now, n].sort((a, b) => a - b) : now.filter((x) => x !== n) };
  });
  const episodeCount = Object.values(episodes).reduce((sum, eps) => sum + eps.length, 0);

  return (
    <form className="space-y-3 rounded-md border border-zinc-800 p-3 text-sm" aria-label={t('Change {title}', { title: r.title })}
      onSubmit={(e) => { e.preventDefault(); save(); }}>
      {!choices && !error && <LoadingLines count={2} />}
      {choices?.seasons && (
        <fieldset>
          <legend className="mb-1 text-zinc-300">{t('Seasons')}</legend>
          <div className="flex flex-wrap gap-x-4 gap-y-1">
            {choices.seasons.map((s) => (
              <label key={s.number} className="flex items-center gap-2">
                <input type="checkbox" checked={seasons.includes(s.number)} disabled={!s.free} onChange={tick(s.number)} />
                {s.number === 0 ? t('Specials') : t('Season {n}', { n: s.number })}
                {!s.free && <span className="text-xs text-zinc-400">{s.state === 'available' ? t('(on the server)') : t('(asked for)')}</span>}
              </label>
            ))}
          </div>
        </fieldset>
      )}
      {choices?.episodes && choices.episodes.map((s) => (
        <fieldset key={s.season}>
          <legend className="mb-1 text-zinc-300">{t('Season {season} episodes', { season: s.season })}</legend>
          <div className="grid grid-cols-1 gap-x-4 gap-y-1 sm:grid-cols-2">
            {s.episodes.map((e) => (
              <label key={e.episode} className="flex min-w-0 items-center gap-2">
                <input type="checkbox" checked={(episodes[s.season] || []).includes(e.episode)} disabled={!e.free}
                  onChange={tickEpisode(s.season, e.episode)} />
                <span className="truncate">{e.episode}. {e.title || t('Episode {n}', { n: e.episode })}</span>
                {!e.free && <span className="shrink-0 text-xs text-zinc-400">{e.has_file ? t('(on the server)') : t('(asked for)')}</span>}
              </label>
            ))}
          </div>
        </fieldset>
      ))}
      {manage && choices.server && (
        <p className="text-zinc-400">
          {choices.rule
            ? t('Goes to {server}, by the rule {rule}.', { server: choices.server, rule: choices.rule })
            : t('Goes to {server}.', { server: choices.server })}
          {choices.tags?.length > 0 && ` ${t('Tags: {list}', { list: choices.tags.join(', ') })}`}
        </p>
      )}
      {manage && choices.servers?.length > 1 && (
        <label className="block">
          {t('Server')}
          <select className="field mt-1" value={server} onChange={(e) => setServer(e.target.value)}>
            <option value="">{t('Where the rules send it')}</option>
            {choices.servers.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
          </select>
        </label>
      )}
      {moved && <p className="text-zinc-400">{t("Save, then press Change again to pick that server's profile and folder.")}</p>}
      {manage && !moved && (
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="block">
            {t('Quality profile')}
            <select className="field mt-1" value={profile} onChange={(e) => setProfile(e.target.value)}>
              <option value="">{settingsName(choices.default_quality_profile_id)
                ? t("Settings' choice ({name})", { name: settingsName(choices.default_quality_profile_id) })
                : t("Settings' choice")}</option>
              {choices.quality_profiles.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
            </select>
          </label>
          <label className="block">
            {t('Folder')}
            <select className="field mt-1" value={folder} onChange={(e) => setFolder(e.target.value)}>
              <option value="">{choices.default_root_folder
                ? t("Settings' choice ({name})", { name: choices.default_root_folder })
                : t("Settings' choice")}</option>
              {choices.root_folders.map((f) => <option key={f} value={f}>{f}</option>)}
            </select>
          </label>
        </div>
      )}
      {error && <p role="alert" className="text-red-400">{error}</p>}
      <div className="flex flex-wrap gap-2">
        <button className="btn h-10"
          disabled={busy || !choices || (choices.seasons && seasons.length === 0) || (choices.episodes && episodeCount === 0)}>
          {t('Save')}
        </button>
        <button type="button" className="btn-quiet h-10" onClick={onCancel}>{t('Cancel')}</button>
      </div>
    </form>
  );
}
