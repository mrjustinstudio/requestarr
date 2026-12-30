import { useEffect, useId, useRef } from 'react';
import { createPortal } from 'react-dom';
import X from 'lucide-react/icons/x';
import { t } from '../i18n.js';

// Open windows, newest last: only the top one answers Esc and Tab, so a
// confirm opened over a window closes alone.
const OPEN = [];

const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

// A styled window over the page (DESIGN-RULES A: no browser pop-ups): a
// title, the words, and buttons. Focus starts on the first button (or the
// one marked data-autofocus; with ``fields``, the first field), stays inside
// while it's open, and goes back to where it was after. Esc and the ✕ close it. It's drawn at the end of
// the page, so a parent with a blur or transform (like the top bar) can't
// shrink it to its own box.
export default function Dialog({ title, onClose, children, footer, wide = false, alert = false, fields = false }) {
  const panel = useRef(null);
  const close = useRef(onClose);
  const titleId = useId();
  const bodyId = useId();
  useEffect(() => {
    close.current = onClose;
  });

  useEffect(() => {
    const opener = document.activeElement;
    const box = panel.current;
    const first = box?.querySelector('[data-autofocus]')
      || (fields && box?.querySelector('input:not([type=hidden]):not([disabled]), select:not([disabled]), textarea:not([disabled])'))
      || box?.querySelector('footer button') || box?.querySelector(FOCUSABLE);
    (first ?? box)?.focus();
    const me = {};
    OPEN.push(me);
    function onKey(e) {
      if (OPEN[OPEN.length - 1] !== me) return;
      if (e.key === 'Escape') {
        e.stopPropagation();
        close.current?.();
        return;
      }
      if (e.key !== 'Tab' || !box) return;
      const items = [...box.querySelectorAll(FOCUSABLE)];
      if (items.length === 0) return;
      const head = items[0];
      const tail = items[items.length - 1];
      const at = document.activeElement;
      if (e.shiftKey && (at === head || !box.contains(at))) {
        e.preventDefault();
        tail.focus();
      } else if (!e.shiftKey && (at === tail || !box.contains(at))) {
        e.preventDefault();
        head.focus();
      }
    }
    document.addEventListener('keydown', onKey, true);
    return () => {
      OPEN.splice(OPEN.indexOf(me), 1);
      document.removeEventListener('keydown', onKey, true);
      if (opener && typeof opener.focus === 'function' && document.contains(opener)) opener.focus();
    };
    // A window's ``fields`` doesn't change while it's open.
  }, [fields]);

  return createPortal(
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4" data-dialog
      onMouseDown={(e) => e.target === e.currentTarget && close.current?.()}>
      <div ref={panel} role={alert ? 'alertdialog' : 'dialog'} aria-modal="true" aria-labelledby={titleId}
        aria-describedby={alert ? bodyId : undefined} tabIndex={-1}
        className={`flex max-h-[calc(100dvh-2rem)] w-full flex-col ${wide ? 'max-w-lg' : 'max-w-md'} rounded-lg border border-zinc-700 bg-zinc-900 p-5 shadow-2xl`}>
        <div className="mb-3 flex items-start gap-3">
          <h2 id={titleId} className="min-w-0 flex-1 text-lg font-medium">{title}</h2>
          {onClose && (
            <button type="button" onClick={() => close.current?.()} aria-label={t('Close')}
              className="-m-2 flex h-9 w-9 shrink-0 items-center justify-center rounded-md text-zinc-400 hover:text-zinc-100 pointer-coarse:h-11 pointer-coarse:w-11">
              <X size={20} aria-hidden="true" />
            </button>
          )}
        </div>
        <div id={bodyId} className="-mx-1 min-h-0 space-y-3 overflow-y-auto px-1 text-sm text-zinc-300">{children}</div>
        {footer && <footer className="mt-5 flex flex-wrap justify-end gap-2">{footer}</footer>}
      </div>
    </div>,
    document.body,
  );
}

// "Are you sure": Cancel (focused first) and a button named for what it
// does, red with ``danger``. Screen readers hear its sentence too.
export function ConfirmDialog({ title, children, confirm, danger = false, busy = false, onConfirm, onCancel }) {
  return (
    <Dialog title={title} onClose={busy ? null : onCancel} alert
      footer={(
        <>
          <button type="button" className="btn-quiet" onClick={onCancel} disabled={busy} data-autofocus>{t('Cancel')}</button>
          <button type="button" className={danger ? 'btn-danger' : 'btn'} onClick={onConfirm} disabled={busy}>{confirm}</button>
        </>
      )}>
      {children}
    </Dialog>
  );
}
