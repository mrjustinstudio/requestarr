import { useCallback, useMemo, useRef, useState } from 'react';
import CircleAlert from 'lucide-react/icons/circle-alert';
import CircleCheck from 'lucide-react/icons/circle-check';
import X from 'lucide-react/icons/x';
import { ToastContext } from '../toasts.js';
import { t } from '../i18n.js';

// At most three of each kind at once; the oldest of that kind goes first,
// so a newer "done" never pushes out an error that's waiting to be closed.
const MOST = 3;

function Toast({ toast, onClose }) {
  const bad = toast.kind === 'failed';
  return (
    <div className={`pointer-events-auto flex items-start gap-2 rounded-lg border bg-zinc-900 p-3 text-sm shadow-lg ${bad ? 'border-red-800' : 'border-zinc-700'}`}>
      <span className={bad ? 'text-red-400' : 'text-emerald-400'}>
        {bad ? <CircleAlert size={20} aria-hidden="true" /> : <CircleCheck size={20} aria-hidden="true" />}
      </span>
      <p className="min-w-0 flex-1 break-words">{toast.text}</p>
      <button type="button" className="-m-2 flex h-9 w-9 shrink-0 items-center justify-center rounded-md text-zinc-400 hover:text-zinc-100 pointer-coarse:h-11 pointer-coarse:w-11"
        aria-label={t('Close')} onClick={() => onClose(toast.id)}>
        <X size={20} aria-hidden="true" />
      </button>
    </div>
  );
}

// Holds the toasts for every page under it. The two live regions are
// always there, so screen readers read each toast as it comes (plain
// aria-live, not the status and alert roles pages use for their own words).
export default function Toasts({ children }) {
  const [list, setList] = useState([]);
  const last = useRef(0);
  const close = useCallback((id) => setList((was) => was.filter((x) => x.id !== id)), []);
  const show = useCallback(
    (text, kind) => {
      if (!text) return;
      last.current += 1;
      const id = last.current;
      setList((was) => {
        const same = was.filter((x) => x.kind === kind);
        const gone = same.length >= MOST ? same[0].id : null;
        return [...was.filter((x) => x.id !== gone), { id, text, kind }];
      });
      if (kind === 'done') setTimeout(() => close(id), 5000);
    },
    [close],
  );
  const value = useMemo(() => ({ done: (text) => show(text, 'done'), failed: (text) => show(text, 'failed') }), [show]);
  const of = (kind) => list.filter((x) => x.kind === kind).map((x) => <Toast key={x.id} toast={x} onClose={close} />);
  return (
    <ToastContext.Provider value={value}>
      {children}
      <div className="pointer-events-none fixed bottom-4 left-4 right-4 z-50 flex flex-col gap-2 sm:left-auto sm:w-96">
        <div aria-live="assertive" data-testid="toasts-failed" className="flex flex-col gap-2">{of('failed')}</div>
        <div aria-live="polite" data-testid="toasts-done" className="flex flex-col gap-2">{of('done')}</div>
      </div>
    </ToastContext.Provider>
  );
}
