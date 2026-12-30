import { useId } from 'react';
import { DoneIcon } from '../icons.jsx';
import { t } from '../i18n.js';

const BUTTON = 'btn-quiet inline-flex h-10 w-full min-w-0 items-center justify-center gap-2';

// A title page's "No longer needed" list for a show (freeUp.js useFreeUp):
// the whole show, then each season on the server. Hide or Esc closes it.
export default function FreeUpList({ item, freeUp, id, onClose }) {
  const { marks, busy, toggle } = freeUp;
  const head = useId();
  const line = (key, name) => (
    <button type="button" className={BUTTON} disabled={busy !== null} onClick={() => toggle(key)}
      aria-label={marks[key] ? t('Undo no longer needed for {name}', { name }) : t('{name} is no longer needed', { name })}>
      <DoneIcon />
      <span className="truncate">{marks[key] ? t('Still needed? Undo') : t('No longer needed')}</span>
    </button>
  );
  const seasons = (item.seasons || []).filter((s) => s.free_up?.can);
  return (
    <div id={id} tabIndex={-1} role="group" aria-labelledby={head} className="max-w-lg space-y-2 rounded-lg border border-zinc-700 p-3 outline-none"
      onKeyDown={(e) => {
        if (e.key === 'Escape') {
          e.preventDefault();
          onClose();
        }
      }}>
      <div className="flex items-center justify-between gap-3">
        <p id={head} className="text-sm font-medium">{t('No longer needed')}</p>
        <button type="button" className="btn-quiet h-8 px-2 text-xs" onClick={onClose}>{t('Hide')}</button>
      </div>
      <ul aria-label={t('What of {title} is no longer needed', { title: item.title })} className="space-y-2">
        <li className="grid grid-cols-[minmax(0,1fr)_12rem] items-center gap-3 text-sm">
          <span>{t('The whole show')}</span>
          {line('all', item.title)}
        </li>
        {seasons.map((s) => (
          <li key={s.number} className="grid grid-cols-[minmax(0,1fr)_12rem] items-center gap-3 text-sm">
            <span>{t('Season {n}', { n: s.number })}</span>
            {line(s.number, t('{title} season {n}', { title: item.title, n: s.number }))}
          </li>
        ))}
      </ul>
    </div>
  );
}
