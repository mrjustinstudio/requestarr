import { useCallback, useEffect, useRef, useState } from 'react';
import { useLocation } from 'react-router';
import { ConfirmDialog } from './Dialog.jsx';
import { ConfirmContext } from '../confirm.js';

// The app's own "are you sure" window (DESIGN-RULES A4.1 and A4.2), in
// place of the browser's own pop-up: a title that names the action, one
// sentence of what happens, then Cancel (focused first) and a button named
// for the action, red unless ``danger: false``. ``ask`` answers true or
// false once the person picks; Esc, the ✕ and leaving the page are Cancel.
export default function Confirm({ children }) {
  const [open, setOpen] = useState(null);
  const answer = useRef(null);

  const ask = useCallback(({ title, body, confirm, danger = true }) => new Promise((resolve) => {
    // A second question while one is open answers the first one "no".
    answer.current?.(false);
    answer.current = resolve;
    setOpen({ title, body, confirm, danger });
  }), []);

  const reply = useCallback((yes) => {
    const resolve = answer.current;
    answer.current = null;
    setOpen(null);
    resolve?.(yes);
  }, []);

  // Back or Forward while it's open: the page that asked is gone, so the
  // answer is no. Closing the app answers no too, so nothing waits forever.
  const { pathname } = useLocation();
  useEffect(() => {
    if (answer.current) reply(false);
  }, [pathname, reply]);
  useEffect(() => () => answer.current?.(false), []);

  return (
    <ConfirmContext.Provider value={ask}>
      {children}
      {open && (
        <ConfirmDialog title={open.title} confirm={open.confirm} danger={open.danger}
          onConfirm={() => reply(true)} onCancel={() => reply(false)}>
          {open.body && <p>{open.body}</p>}
        </ConfirmDialog>
      )}
    </ConfirmContext.Provider>
  );
}
