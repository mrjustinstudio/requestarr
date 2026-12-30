import { useState } from 'react';
import { api } from './api.js';
import { N, t } from './i18n.js';
import { useToast } from './toasts.js';

// No longer needed (services/freeing.py on the server): say a movie, a show
// or one season can go, or take it back. Nothing is removed until an admin
// approves it on Ready to free up.

// Shown with t(ASKED_NOTICE).
export const ASKED_NOTICE = N('Thanks. It’s on the admins’ list, and nothing is removed until one of them says so.');

export function markFree(kind, ids, season = null) {
  return api('/free-ups', { method: 'POST', body: { kind, ...ids, season } });
}

export function unmarkFree(id) {
  return api(`/free-ups/${id}/mine`, { method: 'DELETE' });
}

export function idsOf(item) {
  return item.kind === 'tv' ? { tvdb_id: item.tvdb_id } : { tmdb_id: item.tmdb_id };
}

// 4000000000 as "4.0 GB".
export function bytes(n) {
  if (!n) return null;
  if (n >= 1e12) return `${(n / 1e12).toFixed(1)} TB`;
  if (n >= 1e9) return `${(n / 1e9).toFixed(1)} GB`;
  if (n >= 1e6) return `${Math.round(n / 1e6)} MB`;
  return `${Math.max(1, Math.round(n / 1e3))} KB`;
}

function startMarks(item) {
  const marks = { all: item.free_up?.mine ?? null };
  for (const s of item.seasons || []) if (s.free_up?.can) marks[s.number] = s.free_up.mine ?? null;
  return marks;
}

// A title page's "No longer needed", from its "…" menu (design rule C2.5):
// for a movie, the menu item marks it (or takes the mark back); for a show,
// it opens a list of the whole show and each season that's on the server.
// ``menuItems(openList)`` are the menu's items; components/NoLongerNeeded.jsx
// is the show's list.
export function useFreeUp(item) {
  const toast = useToast();
  const [marks, setMarks] = useState(() => startMarks(item));
  const [busy, setBusy] = useState(null);
  const can = !!item.free_up?.can;

  const toggle = async (key) => {
    if (busy !== null) return;
    setBusy(key);
    try {
      if (marks[key]) {
        await unmarkFree(marks[key]);
        setMarks((m) => ({ ...m, [key]: null }));
        toast.done(t('Taken back: it stays.'));
      } else {
        const got = await markFree(item.kind, idsOf(item), key === 'all' ? null : key);
        setMarks((m) => ({ ...m, [key]: got.id }));
        toast.done(t(ASKED_NOTICE));
      }
    } catch (err) {
      toast.failed(err.message);
    } finally {
      setBusy(null);
    }
  };

  const menuItems = (openList) => {
    if (!can) return [];
    if (item.kind === 'tv') return [{ label: t('No longer needed…'), onSelect: openList }];
    return [{ label: marks.all ? t('Still needed? Undo') : t('No longer needed'), onSelect: () => toggle('all') }];
  };
  return { can, marks, busy, toggle, menuItems };
}
