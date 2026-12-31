import { useEffect, useState } from 'react';
import ArrowDown from 'lucide-react/icons/arrow-down';
import ArrowUp from 'lucide-react/icons/arrow-up';
import X from 'lucide-react/icons/x';
import { api } from '../api.js';
import { byName, languageName } from '../place.js';
import { labels, N, t } from '../i18n.js';
import { useConfirm } from '../confirm.js';
import { useToast } from '../toasts.js';
import EditDialog, { FieldGroup } from '../components/EditDialog.jsx';

// TMDB calls Cantonese "cn"; browsers name it as "yue".
const langName = (code) => languageName(code === 'cn' ? 'yue' : code);

const KIND_OF = { radarr: 'movie', sonarr: 'tv' };

// Sonarr's series types; a rule may pick one (none: as Requestarr finds).
const SERIES_TYPES = labels({ standard: N('Standard'), anime: N('Anime'), daily: N('Daily (episodes by date)') });

const joined = (words) => words.join(', ');

const serverLabel = (s) =>
  s.is_4k
    ? t('{name} (4K {what})', { name: s.name, what: s.service === 'radarr' ? t('movies') : t('TV') })
    : t('{name} ({what})', { name: s.name, what: s.service === 'radarr' ? t('movies') : t('TV') });

function blank(servers) {
  const first = servers.find((s) => s.ready) || servers[0];
  return {
    name: '',
    on: true,
    server_id: first ? first.id : null,
    genres: [],
    languages: [],
    keywords: [],
    user_ids: [],
    role_ids: [],
    quality_profile_id: null,
    root_folder: null,
    tags: [],
    series_type: null,
  };
}

function toggle(list, value) {
  return list.includes(value) ? list.filter((v) => v !== value) : [...list, value];
}

// Checkboxes in a box that scrolls, for genres, languages, profiles and roles.
function Picks({ legend, items, chosen, onChange }) {
  if (!items.length) return null;
  return (
    <fieldset className="text-sm">
      <legend className="mb-1 text-zinc-400">{legend}</legend>
      <div className="grid max-h-40 grid-cols-1 gap-1 overflow-auto rounded-md border border-zinc-800 p-2 sm:grid-cols-2">
        {items.map((it) => (
          <label key={it.id} className="flex min-w-0 items-center gap-2">
            <input type="checkbox" checked={chosen.includes(it.id)} onChange={() => onChange(toggle(chosen, it.id))} />
            <span className="truncate">{it.name}</span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}

function KeywordPicker({ chosen, onChange }) {
  const [q, setQ] = useState('');
  const [found, setFound] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  const search = async () => {
    if (q.trim().length < 2) return;
    setBusy(true);
    setError(null);
    try {
      setFound(await api(`/settings/routing/keywords?q=${encodeURIComponent(q.trim())}`));
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const ids = chosen.map((k) => k.id);
  return (
    <fieldset className="space-y-2 text-sm">
      <legend className="mb-1 text-zinc-400">{t('TMDB keywords')}</legend>
      {chosen.length > 0 && (
        <ul className="flex flex-wrap gap-2" aria-label={t('Chosen keywords')}>
          {chosen.map((k) => (
            <li key={k.id} className="flex items-center gap-1 rounded-full bg-zinc-800 px-2 py-0.5">
              {k.name}
              <button type="button" className="text-zinc-400 hover:text-white" aria-label={t('Remove {name}', { name: k.name })}
                onClick={() => onChange(chosen.filter((c) => c.id !== k.id))}><X size={14} aria-hidden="true" /></button>
            </li>
          ))}
        </ul>
      )}
      <div className="flex gap-2">
        <input className="field" aria-label={t('Find a keyword')} placeholder={t('Like anime')} value={q} data-not-setting
          onChange={(e) => setQ(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') {
              e.preventDefault();
              search();
            }
          }} />
        <button type="button" className="btn-quiet" disabled={busy || q.trim().length < 2} onClick={search}>{t('Find')}</button>
      </div>
      {error && <p role="alert" className="text-red-400">{error}</p>}
      {found && found.length === 0 && <p className="text-zinc-400">{t('No keywords match that.')}</p>}
      {found && found.length > 0 && (
        <ul className="flex flex-wrap gap-2" aria-label={t('Keywords found')}>
          {found.filter((k) => !ids.includes(k.id)).map((k) => (
            <li key={k.id}>
              <button type="button" className="btn-quiet h-8 px-2 text-xs" onClick={() => onChange([...chosen, k])}>
                {t('Add {name}', { name: k.name })}
              </button>
            </li>
          ))}
        </ul>
      )}
    </fieldset>
  );
}

// A rule's edit window: Remove (a saved rule), Cancel, Save. Rules aren't
// connections, so there's no Test.
function RuleDialog({ page, start, onDone, onCancel, onRemove }) {
  const [rule, setRule] = useState(start);
  const [options, setOptions] = useState(null);
  const [optionsError, setOptionsError] = useState(null);
  const [tags, setTags] = useState((start.tags || []).join(', '));
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const server = page.servers.find((s) => s.id === rule.server_id);
  const set = (changes) => setRule((r) => ({ ...r, ...changes }));

  useEffect(() => {
    if (!rule.server_id) return undefined;
    let live = true;
    api(`/settings/routing/servers/${rule.server_id}/options`)
      .then((o) => live && setOptions(o))
      .catch((err) => live && setOptionsError(err.message));
    return () => {
      live = false;
    };
  }, [rule.server_id]);

  const genres = server ? page.genres?.[KIND_OF[server.service]] || [] : [];
  const languages = byName(page.languages, langName).map((code) => ({ id: code, name: langName(code) }));

  const save = async () => {
    setBusy(true);
    setError(null);
    const body = {
      ...rule,
      name: rule.name.trim(),
      tags: tags.split(',').map((x) => x.trim()).filter(Boolean),
    };
    delete body.id;
    delete body.quality_profile_name;
    try {
      const listing = start.id
        ? await api(`/settings/routing/${start.id}`, { method: 'PUT', body })
        : await api('/settings/routing', { method: 'POST', body });
      onDone(listing);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const changeServer = (id) => {
    const next = page.servers.find((s) => s.id === id);
    // Genres differ between movies and TV, and folders between servers.
    const sameKind = server && next && server.service === next.service;
    setOptions(null);
    setOptionsError(null);
    set({
      server_id: id,
      quality_profile_id: null,
      root_folder: null,
      genres: sameKind ? rule.genres : [],
      series_type: next?.service === 'sonarr' ? rule.series_type : null,
    });
  };

  // Busy while it's removed, so Save and Remove can't be pressed again.
  const removing = async () => {
    setBusy(true);
    try {
      await onRemove(setError);
    } finally {
      setBusy(false);
    }
  };

  const folders = options?.root_folders || [];
  const profiles = options?.quality_profiles || [];
  return (
    <EditDialog title={start.id ? t('Edit the rule {name}', { name: start.name }) : t('New rule')}
      onClose={onCancel} onSave={save} onDelete={start.id ? removing : null} busy={busy}
      canSave={!!rule.name.trim() && !!rule.server_id} error={error}>
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="block text-sm">
          <span className="mb-1 block text-zinc-400">{t('Rule name')}</span>
          <input className="field" maxLength={60} value={rule.name} onChange={(e) => set({ name: e.target.value })}
            placeholder={t('Like Anime movies')} data-autofocus />
        </label>
        <label className="block text-sm">
          <span className="mb-1 block text-zinc-400">{t('Send to')}</span>
          <select className="field" value={rule.server_id ?? ''} onChange={(e) => changeServer(Number(e.target.value))}>
            {page.servers.map((s) => (
              <option key={s.id} value={s.id}>{serverLabel(s)}{s.ready ? '' : ` — ${t('not connected')}`}</option>
            ))}
          </select>
        </label>
      </div>
      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" checked={rule.on} onChange={(e) => set({ on: e.target.checked })} />
        {t('Rule is on')}
      </label>
      {/* Turned off when the only roles or profiles it named were removed. */}
      {start.id && !start.on && rule.on && rule.role_ids.length === 0 && rule.user_ids.length === 0 && (
        <p role="status" className="text-xs text-amber-300">
          {t("No roles or users are picked, so once it's on it takes requests from everyone. Pick some below to keep it to them.")}
        </p>
      )}

      <FieldGroup title={t('When')}>
        <p className="text-xs text-zinc-400">
          {t('Fill in only what matters. Every part you fill in must match, and inside a part any one choice will do. With nothing filled in, every request matches.')}
        </p>
        <Picks legend={t('Genres')} items={genres} chosen={rule.genres} onChange={(genres) => set({ genres })} />
        {server && genres.length === 0 && <p className="text-xs text-zinc-400">{t('Genres show once a TMDB key is saved.')}</p>}
        <Picks legend={t('Original language')} items={languages} chosen={rule.languages} onChange={(l) => set({ languages: l })} />
        <KeywordPicker chosen={rule.keywords} onChange={(keywords) => set({ keywords })} />
        <Picks legend={t('Asked by these users')} items={page.users} chosen={rule.user_ids} onChange={(ids) => set({ user_ids: ids })} />
        <Picks legend={t('Asked by someone with these roles')} items={page.roles} chosen={rule.role_ids} onChange={(ids) => set({ role_ids: ids })} />
      </FieldGroup>

      <FieldGroup title={t('Then use')}>
        {optionsError && <p role="alert" className="text-sm text-amber-300">{optionsError}</p>}
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="block text-sm">
            <span className="mb-1 block text-zinc-400">{t('Quality profile')}</span>
            <select className="field" value={rule.quality_profile_id ?? ''}
              onChange={(e) => set({ quality_profile_id: e.target.value ? Number(e.target.value) : null })}>
              <option value="">{t("The server's own")}</option>
              {rule.quality_profile_id && !profiles.some((p) => p.id === rule.quality_profile_id) && (
                <option value={rule.quality_profile_id}>{start.quality_profile_name || t('Profile {id}', { id: rule.quality_profile_id })}</option>
              )}
              {profiles.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
            </select>
          </label>
          <label className="block text-sm">
            <span className="mb-1 block text-zinc-400">{t('Folder')}</span>
            <select className="field" value={rule.root_folder ?? ''} onChange={(e) => set({ root_folder: e.target.value || null })}>
              <option value="">{t("The server's own")}</option>
              {rule.root_folder && !folders.includes(rule.root_folder) && <option value={rule.root_folder}>{rule.root_folder}</option>}
              {folders.map((f) => <option key={f} value={f}>{f}</option>)}
            </select>
          </label>
        </div>
        <label className="block text-sm">
          <span className="mb-1 block text-zinc-400">{t('More tags (with commas)')}</span>
          <input className="field" value={tags} onChange={(e) => setTags(e.target.value)} placeholder={t('Like anime, kids')} />
        </label>
        {server?.service === 'sonarr' && (
          <label className="block text-sm">
            <span className="mb-1 block text-zinc-400">{t('Series type')}</span>
            <select className="field" value={rule.series_type ?? ''} onChange={(e) => set({ series_type: e.target.value || null })}>
              <option value="">{t('Automatic (anime or standard)')}</option>
              {Object.keys(SERIES_TYPES).map((k) => <option key={k} value={k}>{SERIES_TYPES[k]}</option>)}
            </select>
          </label>
        )}
        {server && (
          <p className="text-xs text-zinc-400">{t("A folder or profile a rule picks wins over the server's anime folder or profile, each on its own.")}</p>
        )}
      </FieldGroup>
    </EditDialog>
  );
}

function summary(rule, page) {
  const named = (list, ids) => ids.map((id) => list.find((x) => x.id === id)?.name).filter(Boolean);
  const server = page.servers.find((s) => s.id === rule.server_id);
  const genres = server ? named(page.genres?.[KIND_OF[server.service]] || [], rule.genres) : [];
  const parts = [
    genres.length && t('Genres: {list}', { list: joined(genres) }),
    rule.languages.length && t('Language: {list}', { list: joined(rule.languages.map(langName)) }),
    rule.keywords.length && t('Keywords: {list}', { list: joined(rule.keywords.map((k) => k.name)) }),
    rule.user_ids.length && t('Asked by: {list}', { list: joined(named(page.users, rule.user_ids)) }),
    rule.role_ids.length && t('Roles: {list}', { list: joined(named(page.roles, rule.role_ids)) }),
  ].filter(Boolean);
  return parts.length ? parts.join(' · ') : t('Every request');
}

export default function RoutingCard({ serversKey }) {
  const ask = useConfirm();
  const toast = useToast();
  const [page, setPage] = useState(null);
  const [error, setError] = useState(null);
  const [editing, setEditing] = useState(null); // a rule, or 'new'

  useEffect(() => {
    let live = true;
    api('/settings/routing')
      .then((p) => live && setPage(p))
      .catch((err) => live && setError(err.message));
    return () => {
      live = false;
    };
  }, [serversKey]);

  const listed = (listing) => {
    setPage((p) => ({ ...p, ...listing }));
    setEditing(null);
  };

  const act = async (path, init) => {
    setError(null);
    try {
      listed(await api(path, init));
      return true;
    } catch (err) {
      setError(err.message);
      return false;
    }
  };

  // From its window, a failure shows in the window (``report``), not behind it.
  const remove = async (r, report = setError) => {
    const sure = await ask({
      title: t('Remove the rule {name}?', { name: r.name }),
      body: t('Requests it would have sent go by the next rule that matches, or the default server.'),
      confirm: t('Remove rule'),
    });
    if (!sure) return;
    setError(null);
    report(null);
    try {
      listed(await api(`/settings/routing/${r.id}`, { method: 'DELETE' }));
      toast.done(t('The rule {name} is removed.', { name: r.name }));
    } catch (err) {
      report(err.message);
    }
  };

  const servers = page?.servers || [];
  return (
    <section className="card flex flex-col gap-3" aria-labelledby="routing-title">
      <div>
        <h2 id="routing-title" className="text-lg font-medium">{t('Where requests go')}</h2>
        <p className="text-sm text-zinc-400">
          {t('Rules pick the Radarr or Sonarr for a movie or show, and can pick its quality profile, folder and tags. The first rule that matches wins. Requests no rule takes go to the default server. A rule for a 4K server only takes 4K requests.')}
        </p>
      </div>
      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      {page && servers.length === 0 && <p className="text-sm text-zinc-400">{t('Connect a Radarr or Sonarr first.')}</p>}
      {page && page.rules.length > 0 && (
        <ol className="space-y-2" aria-label={t('Rules, first one first')}>
          {page.rules.map((r, i) => {
            const server = servers.find((s) => s.id === r.server_id);
            return (
              <li key={r.id} className="rounded-md border border-zinc-800 p-3 text-sm">
                {editing?.id === r.id && (
                  <RuleDialog page={page} start={r} onDone={(l) => { listed(l); toast.done(t('Saved.')); }}
                    onCancel={() => setEditing(null)} onRemove={(report) => remove(r, report)} />
                )}
                <div className="flex flex-wrap items-start gap-3">
                    {/* Starts at 16rem, so on a phone the buttons go under instead of squeezing it. */}
                    <div className="min-w-0 flex-[1_1_16rem]">
                      <p className="font-medium">
                        {i + 1}. {r.name}
                        {!r.on && <span className="ml-2 rounded bg-zinc-800 px-1.5 py-0.5 text-xs text-zinc-300">{t('Off')}</span>}
                      </p>
                      <p className="text-zinc-400">{summary(r, page)}</p>
                      <p className="text-zinc-400">
                        {t('Goes to {server}', { server: server ? serverLabel(server) : '?' })}
                        {r.quality_profile_name && ` · ${r.quality_profile_name}`}
                        {r.root_folder && ` · ${r.root_folder}`}
                        {r.tags.length > 0 && ` · ${t('Tags: {list}', { list: r.tags.join(', ') })}`}
                        {r.series_type && ` · ${t('Series type: {type}', { type: SERIES_TYPES[r.series_type] || r.series_type })}`}
                      </p>
                    </div>
                    <div className="flex flex-wrap gap-1">
                      <button type="button" className="btn-quiet h-8 px-2" disabled={i === 0} aria-label={t('Move {name} up', { name: r.name })}
                        onClick={() => act(`/settings/routing/${r.id}/move`, { method: 'POST', body: { by: -1 } })}><ArrowUp size={16} aria-hidden="true" /></button>
                      <button type="button" className="btn-quiet h-8 px-2" disabled={i === page.rules.length - 1} aria-label={t('Move {name} down', { name: r.name })}
                        onClick={() => act(`/settings/routing/${r.id}/move`, { method: 'POST', body: { by: 1 } })}><ArrowDown size={16} aria-hidden="true" /></button>
                      <button type="button" className="btn-quiet h-8 px-2" aria-label={t('Edit the rule {name}', { name: r.name })}
                        onClick={() => setEditing(r)}>{t('Edit')}</button>
                      <button type="button" className="btn-quiet h-8 px-2" aria-label={t('Remove {name}', { name: r.name })}
                        onClick={() => remove(r)}>
                        {t('Remove')}
                      </button>
                    </div>
                  </div>
              </li>
            );
          })}
        </ol>
      )}
      {editing === 'new' && (
        <RuleDialog page={page} start={blank(servers)} onDone={(l) => { listed(l); toast.done(t('Saved.')); }}
          onCancel={() => setEditing(null)} />
      )}
      {page && servers.length > 0 && (
        <button type="button" className="btn-quiet self-start" onClick={() => setEditing('new')}>{t('Add a rule')}</button>
      )}
    </section>
  );
}
