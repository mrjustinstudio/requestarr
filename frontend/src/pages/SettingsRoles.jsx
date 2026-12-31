import { useCallback, useEffect, useState } from 'react';
import { api } from '../api.js';
import { KINDS, KIND_LABEL, fromLimit, toLimit } from '../kinds.js';
import { N, labels, t, tp } from '../i18n.js';
import { useConfirm } from '../confirm.js';
import { same, useSettingsForm } from '../settingsSave.js';

// What a role can do besides asking, in the order the card lists them.
// The words are shown with t(words).
const SWITCHES = [
  ['approve', N("Approve, decline and change everyone's requests")],
  ['see_others', N("See everyone's requests, and who asked")],
  ['report', N('Report a problem')],
  ['better', N('Get a better copy')],
  ['free', N('Say something is no longer needed')],
  ['along', N('Watch as you go')],
  ['advanced', N('Pick the server, quality profile and folder when asking for movies and shows')],
];
// Parts of an admin's work. Roles, Sign-in, Apps, Backups, Status, Ombi and
// making admins stay with admins.
const ADMIN_SWITCHES = [
  ['problems', N("See and handle everyone's problem reports")],
  ['users', N("Add and change users that aren't admins (only with roles that can't do more than this one)")],
  ['settings', N('Change Connections, Requests, Email and Webhooks in Settings')],
];
const ALL_SWITCHES = [...SWITCHES, ...ADMIN_SWITCHES];
const ASK_KINDS = labels({ movie: N('Movies'), tv: N('TV'), book: N('Books'), game: N('Games'), comic: N('Comics'), music: N('Music'), manga: N('Manga'), magazine: N('Magazines'), podcast: N('Podcasts'), youtube: N('YouTube channels'), subtitles: N('Subtitles') });

// The card's choices as the API takes them.
function draftOf(role) {
  return {
    name: role.name,
    kinds: role.kinds,
    auto_kinds: role.auto_kinds,
    auto_4k_kinds: role.auto_4k_kinds || [],
    four_k: !!role.four_k,
    hide_explicit: !!role.hide_explicit,
    limits: Object.fromEntries(KINDS.map((k) => [k, fromLimit(role.limits[k])])),
    ...Object.fromEntries(ALL_SWITCHES.map(([k]) => [k, !!role[k]])),
  };
}

function Ticks({ legend, value, offered, onChange, name }) {
  return (
    <fieldset className="space-y-1">
      <legend className="text-xs text-zinc-400">{legend}</legend>
      <div className="flex flex-wrap gap-x-4 gap-y-1 text-sm">
        {offered.map((k) => (
          <label key={k} className="flex min-h-8 items-center gap-2">
            <input type="checkbox" className="size-4 accent-amber-400" checked={value.includes(k)}
              aria-label={`${ASK_KINDS[k]}: ${legend} (${name})`}
              onChange={(e) => onChange(e.target.checked ? KINDS.filter((x) => x === k || value.includes(x)) : value.filter((x) => x !== k))} />
            {ASK_KINDS[k]}
          </label>
        ))}
      </div>
    </fieldset>
  );
}

function RoleCard({ role, offered, offered4k = [], onSaved, onRemoved }) {
  const ask = useConfirm();
  const [start, setStart] = useState(() => draftOf(role));
  const [draft, setDraft] = useState(start);
  const [error, setError] = useState(null);
  const set = (change) => setDraft((d) => ({ ...d, ...change }));

  // Saved with the page's Save changes, like every other card.
  const { formProps } = useSettingsForm(`role-${role.id}`, {
    dirty: !same(draft, start),
    save: async () => {
      const limits = Object.fromEntries(KINDS.map((k) => [k, toLimit(draft.limits[k])]));
      if (Object.values(limits).some((v) => Number.isNaN(v))) {
        const wrong = t('Limits are whole numbers, or blank to follow the Requests settings.');
        setError(wrong);
        throw new Error(wrong);
      }
      setError(null);
      try {
        const saved = await api(`/roles/${role.id}`, { method: 'PATCH', body: { ...draft, limits } });
        setStart(draftOf(saved));
        setDraft(draftOf(saved));
        onSaved();
      } catch (err) {
        setError(err.message);
        throw err;
      }
    },
    discard: () => {
      setDraft(start);
      setError(null);
    },
  });

  const remove = async () => {
    setError(null);
    // A role someone has can't go: say who has it, without asking or
    // sending anything (if they moved off since, Remove again asks). The
    // count is fetched again: someone may have moved since.
    let profiles = role.profiles;
    try {
      const now = await api('/roles');
      profiles = now.roles.find((r) => r.id === role.id)?.profiles ?? profiles;
    } catch {
      // Ask on the count we have; the server checks again anyway.
    }
    if (profiles > 0) {
      setError(tp(profiles, '{n} user has the {name} role. Give them another role first.',
        '{n} users have the {name} role. Give them another role first.', { name: role.name }));
      return;
    }
    const sure = await ask({
      title: t('Remove the {name} role?', { name: role.name }),
      body: t('Nobody has this role, so no user changes; routing rules stop naming it.'),
      confirm: t('Remove role'),
    });
    if (!sure) return;
    try {
      await api(`/roles/${role.id}`, { method: 'DELETE' });
      onRemoved();
    } catch (err) {
      setError(err.message);
    }
  };

  // Only the kinds that are set up are offered; the others stay as they are.
  const shown = KINDS.filter((k) => offered.includes(k));
  const asks = draft.kinds.filter((k) => shown.includes(k));
  // 4K: the kinds it asks for that a 4K Radarr or Sonarr takes.
  const asks4k = asks.filter((k) => offered4k.includes(k));
  return (
    <section aria-label={t('{name} role', { name: role.name })} className="card space-y-4" onKeyDown={formProps.onKeyDown}>
      <div className="flex flex-wrap items-end justify-between gap-3">
        <label className="block min-w-0 flex-1 text-sm text-zinc-400">
          {t('Name')}
          <input className="field mt-1" value={draft.name} maxLength={40} aria-label={t('Name of the {name} role', { name: role.name })}
            onChange={(e) => set({ name: e.target.value })} />
        </label>
        <p className="text-xs text-zinc-500">
          {tp(role.profiles, '{n} user', '{n} users')}
          {role.starter && ` · ${t('a starting role')}`}
        </p>
      </div>
      <Ticks legend={t('Can search for and ask for')} name={role.name} offered={shown} value={draft.kinds}
        onChange={(kinds) => set({ kinds, auto_kinds: draft.auto_kinds.filter((k) => kinds.includes(k) || !shown.includes(k)) })} />
      {!draft.approve && asks.length > 0 && (
        <Ticks legend={t('Approved without asking')} name={role.name} offered={asks} value={draft.auto_kinds}
          onChange={(auto_kinds) => set({ auto_kinds })} />
      )}
      {draft.approve && <p className="text-xs text-zinc-400">{t('Their own requests approve themselves.')}</p>}
      {asks.length > 0 && (
        <fieldset className="space-y-1">
          <legend className="text-xs text-zinc-400">{t('Request limits (blank follows the Requests settings, 0 means none)')}</legend>
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
            {asks.map((k) => (
              <label key={k} className="space-y-1">
                <span className="block text-xs text-zinc-500">{KIND_LABEL[k]}</span>
                <input className="field" inputMode="numeric" placeholder={t('Default')} aria-label={t('{kind} limit for {name}', { kind: KIND_LABEL[k], name: role.name })}
                  value={draft.limits[k]} onChange={(e) => set({ limits: { ...draft.limits, [k]: e.target.value } })} />
              </label>
            ))}
          </div>
        </fieldset>
      )}
      {asks.includes('podcast') && (
        <fieldset className="space-y-1">
          <legend className="text-xs text-zinc-400">{ASK_KINDS.podcast}</legend>
          <label className="flex min-h-9 cursor-pointer items-center gap-3 text-sm">
            <input type="checkbox" className="size-5 shrink-0 accent-amber-400" checked={draft.hide_explicit}
              aria-label={`${t('Hide explicit podcasts')} (${role.name})`} onChange={(e) => set({ hide_explicit: e.target.checked })} />
            {t('Hide explicit podcasts')}
          </label>
          <p className="text-xs text-zinc-400">
            {t("Uses the podcast's own label. Many ordinary shows are marked explicit for swearing.")}
          </p>
        </fieldset>
      )}
      <fieldset className="space-y-1">
        <legend className="text-xs text-zinc-400">{t('Can also')}</legend>
        {SWITCHES.map(([k, words]) => (
          <label key={k} className="flex min-h-9 cursor-pointer items-center gap-3 text-sm">
            <input type="checkbox" className="size-5 accent-amber-400" checked={draft[k]}
              aria-label={`${t(words)} (${role.name})`} onChange={(e) => set({ [k]: e.target.checked })} />
            {t(words)}
          </label>
        ))}
      </fieldset>
      {asks4k.length > 0 && (
        <fieldset className="space-y-1">
          <legend className="text-xs text-zinc-400">4K</legend>
          <label className="flex min-h-9 cursor-pointer items-center gap-3 text-sm">
            <input type="checkbox" className="size-5 accent-amber-400" checked={draft.four_k}
              aria-label={`${t('Ask for movies and shows in 4K')} (${role.name})`} onChange={(e) => set({ four_k: e.target.checked })} />
            {t('Ask for movies and shows in 4K')}
          </label>
          {draft.four_k && !draft.approve && (
            <Ticks legend={t('Approved without asking in 4K')} name={role.name} offered={asks4k} value={draft.auto_4k_kinds}
              onChange={(auto_4k_kinds) => set({ auto_4k_kinds })} />
          )}
        </fieldset>
      )}
      <fieldset className="space-y-1">
        <legend className="text-xs text-zinc-400">{t('Admin work (only for people you trust with it)')}</legend>
        {ADMIN_SWITCHES.map(([k, words]) => (
          <label key={k} className="flex min-h-9 cursor-pointer items-center gap-3 text-sm">
            <input type="checkbox" className="size-5 shrink-0 accent-amber-400" checked={draft[k]}
              aria-label={`${t(words)} (${role.name})`} onChange={(e) => set({ [k]: e.target.checked })} />
            {t(words)}
          </label>
        ))}
      </fieldset>
      {!role.starter && (
        <div className="flex flex-wrap items-center gap-3">
          <button type="button" className="btn-quiet h-10" onClick={remove} aria-label={t('Remove the {name} role', { name: role.name })}>{t('Remove')}</button>
        </div>
      )}
      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
    </section>
  );
}

export default function RolesSection() {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [name, setName] = useState('');
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      setData(await api('/roles'));
      setError(null);
    } catch (err) {
      setError(err.message);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const add = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api('/roles', { method: 'POST', body: { name } });
      setName('');
      load();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-6">
      <p className="max-w-3xl text-sm text-zinc-400">
        {t("Each user has one role, picked on Users. Admins can do everything. A user's own limits and approved-without-asking choice, set on Users, win over their role's. Kinds a role can't ask for are hidden for its users, in search, Discover and everywhere else.")}
      </p>
      <form onSubmit={add} className="card flex max-w-3xl flex-wrap items-end gap-3">
        <label className="block min-w-0 flex-1 text-sm text-zinc-400">
          {t('New role')}
          <input className="field mt-1" placeholder={t('Family, Friends, Kids…')} maxLength={40} value={name}
            aria-label={t('New role name')} onChange={(e) => setName(e.target.value)} />
        </label>
        <button className="btn" disabled={busy || !name.trim()}>{t('Add role')}</button>
        <p className="w-full text-xs text-zinc-500">{t('A new role starts like User; change it below.')}</p>
      </form>
      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      {data && (
        <div className="grid items-start gap-6 lg:grid-cols-2 min-[112.5rem]:grid-cols-3">
          {data.roles.map((role) => (
            <RoleCard key={role.id} role={role} offered={data.kinds} offered4k={data.kinds_4k || []} onSaved={load} onRemoved={load} />
          ))}
        </div>
      )}
    </div>
  );
}
