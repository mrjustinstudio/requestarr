import { useEffect, useRef } from 'react';
import { useNavigate } from 'react-router';
import { dialogOpen } from './dialogs.js';
import { N } from './i18n.js';

// The keys, as components/Shortcuts.jsx lists them. Each word is shown with t().
export const SHORTCUTS = [
  ['?', N('Show this list')],
  ['/', N('Go to Search')],
  ['↑ ↓', N('Move in a menu')],
  ['Esc', N('Close a menu or window')],
];

function typing(target) {
  if (!target || !(target instanceof Element)) return false;
  return !!target.closest('input, textarea, select, [contenteditable=""], [contenteditable="true"]');
}

function focusSearch(tries = 10) {
  const box = document.querySelector('[data-search-box]');
  if (box) box.focus();
  else if (tries > 0) setTimeout(() => focusSearch(tries - 1), 50);
}

// ? opens the list and / goes to Search, anywhere but in a box being
// typed in or under an open window. Off while onHelp is null (signed out).
export function useShortcuts(onHelp) {
  const navigate = useNavigate();
  const help = useRef(onHelp);
  useEffect(() => {
    help.current = onHelp;
  });
  const on = !!onHelp;
  useEffect(() => {
    if (!on) return undefined;
    const onKey = (e) => {
      if (e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey || typing(e.target) || dialogOpen()) return;
      if (e.key === '?') {
        e.preventDefault();
        help.current?.();
      } else if (e.key === '/') {
        e.preventDefault();
        navigate('/search');
        focusSearch();
      }
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [navigate, on]);
}
