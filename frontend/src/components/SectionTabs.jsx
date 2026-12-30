import { NavLink, useLocation, useNavigate } from 'react-router';
import { t } from '../i18n.js';

// A page's sections as tabs on one line (Settings, System); a phone gets a
// drop-down instead, so nothing wraps. Each section is at base/<to>, and
// its label is an English key drawn with t().
export default function SectionTabs({ base, sections, label, pick }) {
  const { pathname } = useLocation();
  const navigate = useNavigate();
  // None, on a page that says it can't be opened or isn't there: the
  // drop-down then shows its own name, so any section can be picked.
  const current = sections.find((s) => pathname.startsWith(`${base}/${s.to}`))?.to ?? '';
  return (
    <>
      <select className="field sm:hidden" aria-label={pick} value={current}
        onChange={(e) => navigate(`${base}/${e.target.value}`)}>
        {!current && <option value="" disabled>{pick}</option>}
        {sections.map((s) => <option key={s.to} value={s.to}>{t(s.label)}</option>)}
      </select>
      {/* The grey line is a shadow, not a border, so the tabs' underline sits on
          it without spilling out of the row (which would show a scroll bar). */}
      <nav aria-label={label}
        className="hidden overflow-x-auto shadow-[inset_0_-1px_0_rgb(39,39,42)] sm:flex">
        {sections.map((s) => (
          <NavLink key={s.to} to={`${base}/${s.to}`}
            className={({ isActive }) =>
              `shrink-0 whitespace-nowrap border-b-2 px-4 py-2 text-sm transition ${
                isActive ? 'border-amber-400 text-amber-300' : 'border-transparent text-zinc-400 hover:text-zinc-100'
              }`
            }>
            {t(s.label)}
          </NavLink>
        ))}
      </nav>
    </>
  );
}
