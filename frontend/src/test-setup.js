import '@testing-library/jest-dom/vitest';
import { afterEach, vi } from 'vitest';
import { cleanup } from '@testing-library/react';

// The website never uses the browser's own pop-ups (DESIGN-RULES A4.1):
// any test that reaches one fails.
for (const name of ['alert', 'confirm', 'prompt']) {
  window[name] = () => {
    throw new Error(`window.${name}() was called: use the app's own window instead.`);
  };
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
