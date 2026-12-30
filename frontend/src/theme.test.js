import early from '../public/theme-init.js?raw';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { THEME_KEY, applyTheme, followTheme, resolveTheme, setThemeChoice, themeChoice } from './theme.js';

// A device that says it's set to light (or not), and can switch.
function device(light) {
  const listeners = new Set();
  const media = {
    get matches() {
      return light;
    },
    addEventListener: (_, fn) => listeners.add(fn),
    removeEventListener: (_, fn) => listeners.delete(fn),
  };
  vi.stubGlobal('matchMedia', vi.fn(() => media));
  return {
    switchTo(value) {
      light = value;
      listeners.forEach((fn) => fn());
    },
    listeners,
  };
}

beforeEach(() => {
  localStorage.clear();
  delete document.documentElement.dataset.theme;
  document.head.innerHTML = '<meta name="theme-color" content="#18181b">';
});

afterEach(() => {
  localStorage.clear();
});

describe('theme', () => {
  it('starts on System and ignores anything else saved', () => {
    expect(themeChoice()).toBe('system');
    localStorage.setItem(THEME_KEY, 'purple');
    expect(themeChoice()).toBe('system');
    localStorage.setItem(THEME_KEY, 'light');
    expect(themeChoice()).toBe('light');
  });

  it('System follows the device, and is dark when the browser cannot say', () => {
    device(true);
    expect(resolveTheme('system')).toBe('light');
    expect(resolveTheme('dark')).toBe('dark');
    device(false);
    expect(resolveTheme('system')).toBe('dark');
    expect(resolveTheme('light')).toBe('light');
    vi.stubGlobal('matchMedia', undefined);
    expect(resolveTheme('system')).toBe('dark');
  });

  it('marks the page and the browser bar', () => {
    applyTheme('light');
    expect(document.documentElement.dataset.theme).toBe('light');
    expect(document.querySelector('meta[name="theme-color"]').getAttribute('content')).toBe('#f4f4f5');
    applyTheme('dark');
    expect(document.documentElement.dataset.theme).toBe('dark');
    expect(document.querySelector('meta[name="theme-color"]').getAttribute('content')).toBe('#18181b');
  });

  it('saves a choice in this browser, and System saves nothing', () => {
    device(false);
    setThemeChoice('light');
    expect(localStorage.getItem(THEME_KEY)).toBe('light');
    expect(document.documentElement.dataset.theme).toBe('light');
    setThemeChoice('system');
    expect(localStorage.getItem(THEME_KEY)).toBeNull();
    expect(document.documentElement.dataset.theme).toBe('dark');
  });

  it('switches with the device on System only, and stops when asked', () => {
    const d = device(false);
    const stop = followTheme();
    expect(document.documentElement.dataset.theme).toBe('dark');
    d.switchTo(true);
    expect(document.documentElement.dataset.theme).toBe('light');
    setThemeChoice('dark');
    d.switchTo(false);
    d.switchTo(true);
    expect(document.documentElement.dataset.theme).toBe('dark');
    stop();
    expect(d.listeners.size).toBe(0);
  });

  it('picks up a choice made in another tab', () => {
    device(false);
    const stop = followTheme();
    localStorage.setItem(THEME_KEY, 'light');
    window.dispatchEvent(new StorageEvent('storage', { key: THEME_KEY }));
    expect(document.documentElement.dataset.theme).toBe('light');
    stop();
  });

  // public/theme-init.js runs before the page draws, outside the bundle:
  // it has to come to the same answer as theme.js.
  it.each([
    [null, false, 'dark'],
    [null, true, 'light'],
    ['dark', true, 'dark'],
    ['light', false, 'light'],
    ['junk', true, 'light'],
  ])('the early script agrees: saved %s, device light %s', (saved, light, want) => {
    device(light);
    if (saved) localStorage.setItem(THEME_KEY, saved);
    new Function(early)();
    expect(document.documentElement.dataset.theme).toBe(want);
    expect(resolveTheme(themeChoice())).toBe(want);
    expect(document.querySelector('meta[name="theme-color"]').getAttribute('content')).toBe(want === 'light' ? '#f4f4f5' : '#18181b');
  });
});
