import { createContext, useContext, useLayoutEffect, useRef } from 'react';

// DESIGN-RULES B3.4, one save model: each Settings page has Show advanced
// and Save changes in a bar at its top (components/SettingsPage.jsx), "No
// changes" until something changes. Its cards keep what is typed; Save
// changes (or Ctrl/⌘ S) saves every changed card, and leaving the page with
// changes asks first. A card joins with useSettingsForm(); cards that are
// lists (servers, alert services, keys) save through their own windows.

export const SaveContext = createContext(null);
const NOTHING = async () => false;
const NOT_TYPED = new Set(['checkbox', 'radio', 'button', 'submit', 'reset', 'file']);

// A card on a Settings page: ``dirty`` when what is typed differs from what
// is saved; ``save`` checks and saves it (throws, after showing why, when it
// can't); ``discard`` puts the saved values back. Returns Show advanced,
// whether the page is saving, and ``formProps`` for the card's <form>:
// Enter in a box saves the page. Outside a SettingsPage it does nothing.
export function useSettingsForm(key, { dirty, save, discard }) {
  const page = useContext(SaveContext);
  // Layout effects, so a save straight after a change (Enter, Ctrl S) has
  // the card's latest save and knows it changed.
  const card = useRef({ save, discard });
  useLayoutEffect(() => {
    card.current = { save, discard };
  });
  const join = page?.join;
  const setDirty = page?.setDirty;
  useLayoutEffect(() => join?.(key, card), [join, key]);
  useLayoutEffect(() => {
    setDirty?.(key, !!dirty);
  }, [setDirty, key, dirty]);
  const savePage = page?.saveAll ?? NOTHING;
  return {
    showAdvanced: page?.showAdvanced ?? false,
    saving: page?.saving ?? false,
    formProps: {
      onSubmit: (e) => {
        e.preventDefault();
        savePage();
      },
      onKeyDown: (e) => {
        if (e.key !== 'Enter' || !(e.target instanceof HTMLInputElement) || NOT_TYPED.has(e.target.type)) return;
        // Enter that picks a word in an input method (Japanese, Chinese…).
        if (e.nativeEvent?.isComposing || e.keyCode === 229) return;
        e.preventDefault();
        savePage();
      },
    },
  };
}

// The same values? For telling a typed form from the saved one.
export function same(a, b) {
  return JSON.stringify(a) === JSON.stringify(b);
}
