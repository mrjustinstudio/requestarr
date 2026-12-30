import { useEffect, useRef, useState } from 'react';
import { api } from '../api.js';
import { useRights } from '../setUp.js';
import { t } from '../i18n.js';
import { NO_OPTIONS, optionsOffered } from '../requestOptions.js';

function Pick({ label, value, onChange, children }) {
  return (
    <label className="block space-y-1">
      <span className="block text-xs text-zinc-400">{label}</span>
      <select className="field" value={value} onChange={(e) => onChange(e.target.value)}>{children}</select>
    </label>
  );
}

// Under a title page's Request button, in every kind: admins and request
// managers can ask for someone else. For movies, shows and music, they and
// roles that can pick also choose the Radarr, Sonarr or Lidarr, quality
// profile and folder.
// With ``open`` given, the page opens it (from its "…" menu, say) and
// ``onClose`` hides it again (Hide, or Esc); there's no button of its own
// then. ``boxId`` is the box's id, so the page can move focus into it.
export default function RequestOptions({ item, value, onChange, people, onPeople, open: shown, onClose, boxId }) {
  const rights = useRights();
  const forOthers = !!rights.approve;
  const picksWhere = ['movie', 'tv', 'music'].includes(item.kind) && !!(rights.approve || rights.advanced);
  const [opened, setOpen] = useState(false);
  const open = shown === undefined ? opened : shown;
  const [where, setWhere] = useState(null);
  const [error, setError] = useState(null);
  const kind = item.kind;
  const serverId = value.server_id;
  // When the box goes away (the title got requested, a format switch), its
  // picks go too: a closed "Request options…" always means "for me".
  const change = useRef(onChange);
  useEffect(() => {
    change.current = onChange;
  });
  useEffect(() => () => change.current(NO_OPTIONS), []);

  useEffect(() => {
    if (!open || !forOthers || people) return;
    api('/requests/people').then((r) => onPeople(r.people), (err) => setError(err.message));
  }, [open, forOthers, people, onPeople]);

  useEffect(() => {
    if (!open || !picksWhere) return;
    let gone = false;
    const query = new URLSearchParams({ kind, ...(serverId ? { server_id: serverId } : {}) });
    api(`/requests/where?${query}`).then((r) => !gone && setWhere(r), (err) => !gone && setError(err.message));
    return () => {
      gone = true;
    };
  }, [open, picksWhere, kind, serverId]);

  // An older server doesn't know these picks (its rights don't say).
  if (!optionsOffered(rights, kind)) return null;
  const set = (changes) => onChange({ ...value, ...changes });
  const close = () => {
    setOpen(false);
    onClose?.();
    onChange(NO_OPTIONS);
  };
  if (!open) {
    if (shown !== undefined) return null;
    return (
      <button type="button" className="btn-quiet h-9 px-3 text-sm" aria-expanded="false" onClick={() => setOpen(true)}>
        {t('Request options…')}
      </button>
    );
  }
  const profiles = where?.quality_profiles || [];
  const folders = where?.root_folders || [];
  const defaultProfile = profiles.find((p) => p.id === where?.default_quality_profile_id);
  const picked = value.server_id || value.quality_profile_id || value.root_folder;
  const pinned = where?.servers.find((s) => s.id === where.server_id);
  return (
    <fieldset id={boxId} tabIndex={shown === undefined ? undefined : -1} className="card max-w-lg space-y-3 p-3"
      onKeyDown={shown === undefined ? undefined : (e) => {
        if (e.key === 'Escape') close();
      }}>
      <legend className="sr-only">{t('Request options')}</legend>
      <div className="flex items-center justify-between gap-2">
        <p className="text-sm font-medium">{t('Request options')}</p>
        <button type="button" className="btn-quiet h-8 px-2 text-xs" aria-expanded="true" onClick={close}>{t('Hide')}</button>
      </div>
      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      {forOthers && (
        <Pick label={t('Ask for')} value={value.for_user_id} onChange={(for_user_id) => set({ for_user_id })}>
          <option value="">{t('Me')}</option>
          {(people || []).map((p) => (
            <option key={p.id} value={p.id} disabled={!p.kinds.includes(kind)}>
              {p.kinds.includes(kind) ? p.name : t("{name} (their role can't ask for this)", { name: p.name })}
            </option>
          ))}
        </Pick>
      )}
      {picksWhere && where && (
        <>
          {where.servers.length > 1 && (
            <Pick label={t('Server')} value={value.server_id}
              onChange={(server_id) => set({ server_id, quality_profile_id: '', root_folder: '' })}>
              {/* Rules for where requests go are for Radarr and Sonarr only. */}
              <option value="">{kind === 'music' ? t('Default Lidarr') : t('Where the rules send it')}</option>
              {where.servers.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
            </Pick>
          )}
          <Pick label={t('Quality profile')} value={value.quality_profile_id} onChange={(quality_profile_id) => set({ quality_profile_id })}>
            <option value="">{defaultProfile ? t('Default: {name}', { name: defaultProfile.name }) : t('Default')}</option>
            {profiles.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </Pick>
          <Pick label={t('Folder')} value={value.root_folder} onChange={(root_folder) => set({ root_folder })}>
            <option value="">{where.default_root_folder ? t('Default: {name}', { name: where.default_root_folder }) : t('Default')}</option>
            {folders.map((f) => <option key={f} value={f}>{f}</option>)}
          </Pick>
          {picked && pinned && kind !== 'music' && (
            <p className="text-xs text-zinc-500">{t("A pick keeps it on {server}: rules for where requests go don't move it.", { server: pinned.name })}</p>
          )}
          {item.four_k && <p className="text-xs text-zinc-500">{t('The server, profile and folder are for the regular request. In 4K it goes to the 4K server.')}</p>}
        </>
      )}
    </fieldset>
  );
}
