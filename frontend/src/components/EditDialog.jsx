import { useContext, useEffect, useId, useRef, useState } from 'react';
import Dialog from './Dialog.jsx';
import LeaveGuard from './LeaveGuard.jsx';
import { t } from '../i18n.js';
import { SaveContext } from '../settingsSave.js';

// The edit window for a connection or other card (DESIGN-RULES A4.4): its
// fields, grouped with headings, then Delete (red, far left) … Test,
// Cancel, Save. Test checks what's typed, before anything is saved. Enter in
// a box (or Ctrl/⌘ S) saves, and focus starts on the first field.
//
// ``onTest`` and ``onDelete`` are left out where a card has neither;
// ``deleteLabel`` names the red button (Remove, Disconnect…). ``canSave`` and
// ``canTest`` grey them out until the fields are filled in. ``changed``: a
// change that isn't typing (like a button that drops a saved token).
export default function EditDialog({
  title,
  onClose,
  onSave,
  onTest,
  onDelete,
  deleteLabel,
  saveLabel,
  testLabel,
  busy = false,
  changed = false,
  canSave = true,
  canTest = true,
  error,
  notice,
  children,
}) {
  const formId = useId();
  const form = useRef(null);
  // Once something is typed (or ``changed``: a change that isn't typing),
  // leaving the page asks first: through the Settings page's guard, or this
  // window's own on other pages. Boxes marked data-not-setting (a test
  // address, a search) don't count.
  const page = useContext(SaveContext);
  const [typing, setTyping] = useState(false);
  const typed = typing || changed;
  const tellPage = page?.setWindowTyped;
  useEffect(() => {
    if (!tellPage) return undefined;
    tellPage(formId, typed);
    return () => tellPage(formId, false);
  }, [tellPage, formId, typed]);
  // Ctrl/⌘ S saves this window, when it's the top one (not under a confirm).
  useEffect(() => {
    const onKey = (e) => {
      if (!(e.ctrlKey || e.metaKey) || e.altKey || e.key.toLowerCase() !== 's' || !form.current) return;
      // Never the browser's own Save page, even with a confirm on top.
      e.preventDefault();
      const windows = document.querySelectorAll('[data-dialog]');
      if (windows[windows.length - 1]?.contains(form.current)) form.current.requestSubmit();
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, []);
  return (
    <Dialog title={title} onClose={busy ? null : onClose} wide fields
      footer={(
        <>
          {onDelete && (
            <button type="button" className="btn-danger mr-auto" disabled={busy} onClick={onDelete}>
              {deleteLabel || t('Remove')}
            </button>
          )}
          {onTest && (
            <button type="button" className="btn-quiet" disabled={busy || !canTest} onClick={onTest}>
              {testLabel || t('Test')}
            </button>
          )}
          <button type="button" className="btn-quiet" disabled={busy} onClick={onClose}>{t('Cancel')}</button>
          <button type="submit" form={formId} className="btn" disabled={busy || !canSave}>
            {saveLabel || t('Save')}
          </button>
        </>
      )}>
      <form id={formId} ref={form} className="space-y-3" noValidate
        onChangeCapture={(e) => e.target.closest?.('[data-not-setting]') || setTyping(true)}
        onSubmit={(e) => {
          e.preventDefault();
          if (!busy && canSave) onSave();
        }}>
        {children}
      </form>
      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      {notice && <p role="status" className="text-sm text-emerald-400">{notice}</p>}
      {!page && <LeaveGuard changed={typed} />}
    </Dialog>
  );
}

// A heading over a group of fields in an edit window.
export function FieldGroup({ title, children }) {
  return (
    <fieldset className="space-y-3 border-t border-zinc-800 pt-3 first:border-t-0 first:pt-0">
      <legend className="float-left mb-1 w-full text-xs font-medium uppercase tracking-wide text-zinc-400">{title}</legend>
      {children}
    </fieldset>
  );
}
