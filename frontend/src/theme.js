// The website's light and dark looks. Each browser keeps its own choice on
// My account: System (the device's own light or dark setting, the default),
// Light or Dark. index.css swaps every colour when <html> has
// data-theme="light". public/theme-init.js runs the same rules before the
// page draws, so it never flashes the wrong look; keep the two the same.
import { N } from './i18n.js';

export const THEME_KEY = 'requestarr.theme';
// Sent on window when this page changes the choice (the account menu, My account).
export const THEME_EVENT = 'requestarr-theme';

// Each word is shown with t(word).
export const THEME_CHOICES = [
  ['system', N('System')],
  ['light', N('Light')],
  ['dark', N('Dark')],
];

// The browser bar's colour on phones, per look.
export const BAR_COLOUR = { light: '#f4f4f5', dark: '#18181b' };

const LIGHT_QUERY = '(prefers-color-scheme: light)';

export function themeChoice() {
  try {
    const v = window.localStorage.getItem(THEME_KEY);
    return v === 'light' || v === 'dark' ? v : 'system';
  } catch {
    return 'system';
  }
}

// Light or dark for a choice. System asks the device, and is dark when the
// browser can't say.
export function resolveTheme(choice) {
  if (choice === 'light' || choice === 'dark') return choice;
  return window.matchMedia?.(LIGHT_QUERY).matches ? 'light' : 'dark';
}

export function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  document.querySelector('meta[name="theme-color"]')?.setAttribute('content', BAR_COLOUR[theme]);
}

export function setThemeChoice(choice) {
  try {
    if (choice === 'system') window.localStorage.removeItem(THEME_KEY);
    else window.localStorage.setItem(THEME_KEY, choice);
  } catch {
    // Private windows can refuse storage: the look still changes for now.
  }
  applyTheme(resolveTheme(choice));
  window.dispatchEvent(new Event(THEME_EVENT));
}

// Keeps the look right while the page is open: when the device switches
// between light and dark (on System), and when another tab changes the
// choice. Returns a function that stops it.
export function followTheme() {
  const update = () => applyTheme(resolveTheme(themeChoice()));
  const media = window.matchMedia?.(LIGHT_QUERY);
  media?.addEventListener?.('change', update);
  const onStorage = (e) => {
    if (e.key === THEME_KEY || e.key === null) update();
  };
  window.addEventListener('storage', onStorage);
  update();
  return () => {
    media?.removeEventListener?.('change', update);
    window.removeEventListener('storage', onStorage);
  };
}
