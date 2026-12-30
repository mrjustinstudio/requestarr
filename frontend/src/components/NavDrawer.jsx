import { useEffect, useRef, useState } from 'react';
import Menu from 'lucide-react/icons/menu';
import PanelLeftClose from 'lucide-react/icons/panel-left-close';
import PanelLeftOpen from 'lucide-react/icons/panel-left-open';
import X from 'lucide-react/icons/x';
import { t } from '../i18n.js';

// The phone menu and the folding sidebar. Requestarr, Arcadarr and Bindarr
// carry the same copy of this file, so the three apps behave alike:
//
// - Under 768 px the sidebar is hidden. A top bar has the app name and a
//   menu button; the button slides the menu in from the left over a dimmed
//   backdrop. A backdrop tap, Esc, choosing a link or the close button
//   closes it. Focus stays inside while it's open and goes back to the
//   menu button after (mark it data-menu-opener: a tap doesn't focus a
//   button in Safari), and the page behind doesn't scroll.
// - From 768 px the sidebar has a button that folds it to an icon rail,
//   remembered in this browser (useSidebarCollapsed).

export const MENU_ID = 'app-menu';
export const WIDE = '(min-width: 768px)';

const FOCUSABLE = [
  'a[href]',
  'button:not([disabled])',
  'input:not([disabled])',
  'select:not([disabled])',
  'textarea:not([disabled])',
  '[tabindex]:not([tabindex="-1"])',
].join(',');

export default function NavDrawer({ open, onClose, label = t('Menu'), className = '', style, children }) {
  const panel = useRef(null);
  const close = useRef(onClose);
  // Kept current after each render (not during it), before the effect
  // below runs; the key and click handlers read it when they fire.
  useEffect(() => {
    close.current = onClose;
  });

  useEffect(() => {
    if (!open) return undefined;
    const opener = document.activeElement;
    const overflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    const first = panel.current?.querySelector(FOCUSABLE);
    (first ?? panel.current)?.focus();

    function onKey(e) {
      // A window opened from the drawer (a confirm) has the keys.
      if (document.querySelector('[data-dialog]')) return;
      if (e.key === 'Escape') {
        close.current();
        return;
      }
      if (e.key !== 'Tab' || !panel.current) return;
      const items = [...panel.current.querySelectorAll(FOCUSABLE)];
      if (items.length === 0) {
        e.preventDefault();
        return;
      }
      const head = items[0];
      const tail = items[items.length - 1];
      const at = document.activeElement;
      const outside = !panel.current.contains(at);
      if (e.shiftKey && (at === head || outside)) {
        e.preventDefault();
        tail.focus();
      } else if (!e.shiftKey && (at === tail || outside)) {
        e.preventDefault();
        head.focus();
      }
    }
    // A window that grows past the phone width has its sidebar back.
    const wide = window.matchMedia?.(WIDE);
    const onWide = (e) => {
      if (e.matches) close.current();
    };
    document.addEventListener('keydown', onKey);
    wide?.addEventListener?.('change', onWide);
    return () => {
      document.removeEventListener('keydown', onKey);
      wide?.removeEventListener?.('change', onWide);
      document.body.style.overflow = overflow;
      // Back to the menu button. A tap doesn't focus a button in Safari
      // (or a click sent by a script), so don't count on activeElement.
      const back = document.querySelector('[data-menu-opener]') ?? opener;
      if (back instanceof HTMLElement && back.isConnected) back.focus();
    };
  }, [open]);

  if (!open) return null;
  return (
    <div className="md:hidden fixed inset-0 z-50">
      <div
        className="nav-backdrop absolute inset-0 bg-black/60"
        onClick={() => close.current()}
        aria-hidden="true"
        data-testid="menu-backdrop"
      />
      <div
        ref={panel}
        id={MENU_ID}
        role="dialog"
        aria-modal="true"
        aria-label={label}
        tabIndex={-1}
        className={`nav-drawer absolute inset-y-0 left-0 flex w-72 max-w-[85vw] flex-col overflow-y-auto shadow-xl outline-hidden ${className}`}
        style={style}
        onClick={(e) => {
          // A link, or a button marked data-closes-menu (one that opens
          // something else, like a dialog), closes the menu.
          if (e.target.closest('a[href], [data-closes-menu]')) close.current();
        }}
      >
        {children}
      </div>
    </div>
  );
}

export function useSidebarCollapsed(key) {
  const [collapsed, setCollapsed] = useState(() => {
    try {
      return localStorage.getItem(key) === '1';
    } catch {
      return false;
    }
  });
  useEffect(() => {
    try {
      localStorage.setItem(key, collapsed ? '1' : '0');
    } catch {
      // A browser that blocks storage just doesn't remember.
    }
  }, [key, collapsed]);
  return [collapsed, setCollapsed];
}

export function MenuIcon() {
  return <Menu size={22} strokeWidth={2} aria-hidden="true" />;
}

export function CloseIcon() {
  return <X size={22} strokeWidth={2} aria-hidden="true" />;
}

// Folds the sidebar, or opens it again.
export function FoldIcon({ folded }) {
  const Fold = folded ? PanelLeftOpen : PanelLeftClose;
  return <Fold size={18} strokeWidth={2} aria-hidden="true" />;
}
