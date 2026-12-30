import X from 'lucide-react/icons/x';
import { recentLine } from '../recent.js';
import { t } from '../i18n.js';

// Under an empty search box: what you looked for before. Pressing one runs
// it again.
export function RecentSearches({ rows, onPick, onRemove, onClear }) {
  if (rows.length === 0) return null;
  return (
    <section aria-label={t('Recent searches')} className="max-w-5xl">
      <div className="mb-2 flex items-center justify-between gap-3">
        <h2 className="font-medium">{t('Recent searches')}</h2>
        <button type="button" className="btn-quiet" onClick={onClear}>{t('Clear all')}</button>
      </div>
      <ul className="divide-y divide-zinc-800 rounded-lg border border-zinc-800 bg-zinc-900">
        {rows.map((r) => (
          <li key={r.id} className="flex items-center">
            <button type="button" onClick={() => onPick(r)} className="min-w-0 flex-1 rounded-lg px-4 py-2.5 text-left hover:bg-zinc-800">
              <span className="block truncate text-zinc-100">{r.words}</span>
              <span className="block truncate text-sm text-zinc-400">{recentLine(r)}</span>
            </button>
            <button type="button" aria-label={t('Remove {words} from recent searches', { words: r.words })} onClick={() => onRemove(r.id)}
              className="mr-1 flex size-11 shrink-0 items-center justify-center rounded-md text-zinc-400 hover:bg-zinc-800 hover:text-zinc-100">
              <X size={20} aria-hidden="true" />
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}
