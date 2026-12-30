import { useEffect, useId, useRef, useState } from 'react';
import Ellipsis from 'lucide-react/icons/ellipsis';

// The "…" menu at the end of a title page's row of actions (design rule
// C5): the actions used less often. ``items`` are { label, onSelect }; with
// none there's no menu. Esc, Tab or a click elsewhere closes it, and the
// arrow keys move between its items. ``ref`` reaches its button, for pages
// that send focus back to it. The menu opens to the left of the button, or
// to the right when the button is too near the screen's left edge (a row
// that wrapped on a phone).
export default function MoreMenu({ label, items, ref }) {
  const [open, setOpen] = useState(false);
  const [toRight, setToRight] = useState(false);
  const own = useRef(null);
  const button = ref || own;
  const menu = useRef(null);
  const id = useId();

  useEffect(() => {
    if (!open) return undefined;
    menu.current?.querySelector('[role="menuitem"]')?.focus();
    const away = (e) => {
      if (!menu.current?.contains(e.target) && !button.current?.contains(e.target)) setOpen(false);
    };
    document.addEventListener('mousedown', away);
    return () => document.removeEventListener('mousedown', away);
  }, [open, button]);

  if (items.length === 0) return null;
  const close = () => {
    setOpen(false);
    button.current?.focus();
  };
  const keys = (e) => {
    const all = [...menu.current.querySelectorAll('[role="menuitem"]')];
    const at = all.indexOf(document.activeElement);
    const go = (i) => {
      e.preventDefault();
      all[(i + all.length) % all.length]?.focus();
    };
    if (e.key === 'Escape') {
      e.preventDefault();
      close();
    } else if (e.key === 'Tab') setOpen(false);
    else if (e.key === 'ArrowDown') go(at + 1);
    else if (e.key === 'ArrowUp') go(at - 1);
    else if (e.key === 'Home') go(0);
    else if (e.key === 'End') go(all.length - 1);
  };
  return (
    <div className="relative">
      <button ref={button} type="button" className="btn-quiet flex h-10 w-10 items-center justify-center px-0 pointer-coarse:h-11 pointer-coarse:w-11"
        aria-label={label} aria-haspopup="menu" aria-expanded={open} aria-controls={open ? id : undefined}
        onClick={() => {
          const rem = parseFloat(getComputedStyle(document.documentElement).fontSize) || 16;
          setToRight((button.current?.getBoundingClientRect().right ?? 0) < 13 * rem + 8);
          setOpen((was) => !was);
        }}>
        <Ellipsis size={20} aria-hidden="true" />
      </button>
      {open && (
        <div ref={menu} id={id} role="menu" aria-label={label} onKeyDown={keys}
          className={`absolute ${toRight ? 'left-0' : 'right-0'} z-20 mt-1 min-w-52 rounded-lg border border-zinc-700 bg-zinc-900 p-1 shadow-lg`}>
          {items.map((item) => (
            <button key={item.label} type="button" role="menuitem"
              className="flex min-h-10 w-full items-center rounded-md px-3 text-left text-sm hover:bg-zinc-800 focus:bg-zinc-800 pointer-coarse:min-h-11"
              onClick={() => {
                close();
                item.onSelect();
              }}>
              {item.label}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
