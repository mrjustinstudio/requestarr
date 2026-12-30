import { t } from '../i18n.js';
import { SHORTCUTS } from '../shortcuts.js';
import Dialog from './Dialog.jsx';

// The list the account menu's Keyboard shortcuts (and ?) opens.
export default function ShortcutsDialog({ onClose }) {
  return (
    <Dialog title={t('Keyboard shortcuts')} onClose={onClose}
      footer={<button type="button" className="btn-quiet" onClick={onClose}>{t('Close')}</button>}>
      <dl className="grid grid-cols-[auto_1fr] items-center gap-x-4 gap-y-2">
        {SHORTCUTS.map(([keys, word]) => (
          <div key={keys} className="contents">
            <dt><kbd className="rounded border border-zinc-700 bg-zinc-950 px-2 py-0.5 font-mono text-xs text-zinc-200">{keys}</kbd></dt>
            <dd>{t(word)}</dd>
          </div>
        ))}
      </dl>
    </Dialog>
  );
}
