import { useCallback, useEffect, useRef, useState } from 'react';
import Save from 'lucide-react/icons/save';
import Undo from 'lucide-react/icons/undo-2';
import Advanced from 'lucide-react/icons/settings-2';
import LeaveGuard from './LeaveGuard.jsx';
import { dialogOpen } from '../dialogs.js';
import { useToast } from '../toasts.js';
import { t } from '../i18n.js';
import { SaveContext } from '../settingsSave.js';

// The bar at the top of a Settings page (DESIGN-RULES B2.1): Save changes
// and Discard changes on the left, each an icon over its label, and Show
// advanced on the right (settingsSave.js has the rules and the cards' side).
const ADVANCED = 'requestarr-settings-advanced';

function readAdvanced() {
  try {
    return localStorage.getItem(ADVANCED) === '1';
  } catch {
    return false;
  }
}

export default function SettingsPage({ children, advanced = false }) {
  const toast = useToast();
  // Each card's latest {save, discard}, by its key, in the order they joined.
  const forms = useRef(new Map());
  // The changed cards: the ref at once (a save straight after a change sees
  // it), the state for drawing the bar.
  const [dirty, setDirtyKeys] = useState(() => new Set());
  const dirtyNow = useRef(dirty);
  const [saving, setSaving] = useState(false);
  const busy = useRef(false);
  const [showAdvanced, setShowAdvanced] = useState(readAdvanced);
  // The open edit windows with something typed, by id: leaving asks, but
  // the bar's Save changes is only for the cards (a window has its own).
  const [typedWindows, setTypedWindows] = useState(() => new Set());
  const setWindowTyped = useCallback((id, on) => {
    setTypedWindows((was) => {
      if (was.has(id) === on) return was;
      const next = new Set(was);
      if (on) next.add(id);
      else next.delete(id);
      return next;
    });
  }, []);
  const windowTyped = typedWindows.size > 0;

  const setDirty = useCallback((key, on) => {
    const was = dirtyNow.current;
    if (was.has(key) === on) return;
    const next = new Set(was);
    if (on) next.add(key);
    else next.delete(key);
    dirtyNow.current = next;
    setDirtyKeys(next);
  }, []);

  const join = useCallback((key, card) => {
    forms.current.set(key, card);
    return () => {
      forms.current.delete(key);
      setDirty(key, false);
    };
  }, [setDirty]);

  // Every changed card, one after another. A card that can't save shows
  // why itself and stays changed; the rest still save.
  const saveAll = useCallback(async () => {
    if (busy.current) return false;
    const keys = [...forms.current.keys()].filter((k) => dirtyNow.current.has(k));
    if (keys.length === 0) return true;
    busy.current = true;
    setSaving(true);
    let failed = 0;
    for (const key of keys) {
      try {
        await forms.current.get(key)?.current.save();
      } catch {
        failed += 1;
      }
    }
    busy.current = false;
    setSaving(false);
    if (failed) toast.failed(t("Some changes weren't saved. The card says why."));
    else toast.done(t('Saved.'));
    return failed === 0;
  }, [toast]);

  const discardAll = useCallback(() => {
    for (const key of dirtyNow.current) forms.current.get(key)?.current.discard();
  }, []);

  const changed = dirty.size > 0;

  // Ctrl/⌘ S saves the page (A5.1); an edit window open over it saves
  // itself (components/EditDialog.jsx).
  useEffect(() => {
    const onKey = (e) => {
      if (!(e.ctrlKey || e.metaKey) || e.altKey || e.key.toLowerCase() !== 's') return;
      e.preventDefault();
      if (dialogOpen()) return;
      if (dirtyNow.current.size === 0) toast.done(t('No changes to save.'));
      else saveAll();
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [saveAll, toast]);

  const toggle = () => {
    setShowAdvanced((was) => {
      try {
        localStorage.setItem(ADVANCED, was ? '0' : '1');
      } catch {
        // Private windows may not keep it; it still works for this page.
      }
      return !was;
    });
  };

  return (
    <SaveContext.Provider value={{ join, setDirty, showAdvanced, saving, saveAll, setWindowTyped }}>
      <div className="space-y-6">
        <div role="toolbar" aria-label={t('Page actions')}
          className="sticky top-14 z-10 -mx-1 flex flex-wrap items-center gap-1 rounded-lg bg-zinc-950/90 px-1 py-1 backdrop-blur">
          <ToolButton icon={Save} onClick={saveAll} disabled={!changed || saving} strong={changed && !saving}
            aria-keyshortcuts="Control+S Meta+S">
            {saving ? t('Saving…') : changed ? t('Save changes') : t('No changes')}
          </ToolButton>
          {changed && !saving && <ToolButton icon={Undo} onClick={discardAll}>{t('Discard changes')}</ToolButton>}
          {advanced && (
            <div className="ml-auto">
              <ToolButton icon={Advanced} onClick={toggle} on={showAdvanced}>
                {showAdvanced ? t('Hide advanced') : t('Show advanced')}
              </ToolButton>
            </div>
          )}
        </div>
        {children}
      </div>
      <LeaveGuard changed={changed || windowTyped} saving={saving} />
    </SaveContext.Provider>
  );
}

// A toolbar action: its icon over a short label, 44 px tall to tap.
// ``strong``: amber, for Save changes while there's something to save;
// ``on``: a toggle that's on.
function ToolButton({ icon: Icon, children, strong = false, on = false, ...rest }) {
  const tone = strong ? 'text-amber-400' : on ? 'text-zinc-100' : 'text-zinc-300';
  return (
    <button type="button" {...rest}
      className={`flex min-h-11 min-w-16 flex-col items-center justify-center gap-0.5 rounded-md px-2 py-1 text-xs ${tone} hover:bg-zinc-800 disabled:text-zinc-500 disabled:hover:bg-transparent`}>
      <Icon size={20} aria-hidden="true" />
      {children}
    </button>
  );
}
