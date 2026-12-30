import { N } from './i18n.js';

// System: the same pages in every one of our apps (DESIGN-RULES.md, B4),
// each at /system/<section>. Labels are English keys: draw them with t().
export const SYSTEM_SECTIONS = [
  { to: 'status', label: N('Status') },
  { to: 'tasks', label: N('Tasks') },
  { to: 'backup', label: N('Backup') },
  { to: 'updates', label: N('Updates') },
  { to: 'events', label: N('Events') },
  { to: 'logs', label: N('Logs') },
];

// The guides, the website and the code, for "How to fix" and More info.
export const GUIDE = 'https://wiki.mrjustin.studio/requestarr';
export const WEBSITE = 'https://requestarr.app';
export const SOURCE = 'https://github.com/mrjustinstudio/requestarr';

// Where a health check's problem is put right: a guide page, or a page here.
const FIX_GUIDE = { install: `${GUIDE}/install`, help: `${GUIDE}/help` };
const FIX_PAGE = { backup: '/system/backup', tasks: '/system/tasks', connections: '/settings/connections' };

export function fixFor(check) {
  if (check.ok || !check.fix) return null;
  if (FIX_PAGE[check.fix]) return { to: FIX_PAGE[check.fix] };
  return { href: FIX_GUIDE[check.fix] || `${GUIDE}/help` };
}
