// Browser journeys against a throwaway Requestarr on 127.0.0.1 with an empty
// data folder (made-up account only). Playwright and axe are never installed
// in the app: on this PC they come from the shared test tools, and in a
// workflow from `npm install --no-save` in that job only. Files end in .e2e.js
// so vitest leaves them alone.
import { randomBytes } from 'node:crypto';
import { defineConfig } from '@playwright/test';

// The made-up account's password, made once here in the runner. Playwright
// starts a new worker after a failed test, and that worker loads the journeys
// again; a password made there would differ from the one the account was made
// with. Workers inherit the runner's environment, so they all see this one.
const made = !process.env.E2E_PASS;
process.env.E2E_PASS ||= `e2e-${randomBytes(12).toString('hex')}`;
// In a workflow, GitHub hides it in the log from here on.
if (made && process.env.GITHUB_ACTIONS) console.log(`::add-mask::${process.env.E2E_PASS}`);

export default defineConfig({
  testDir: '.',
  workers: 1,
  fullyParallel: false,
  retries: 0,
  outputDir: 'results',
  // The list only, no HTML report: its step titles show what was typed
  // (Fill "the password"). What failed is in results/ as screenshots.
  reporter: [['list']],
  use: {
    baseURL: process.env.REQUESTARR_URL || 'http://127.0.0.1:7979',
    // No traces or videos: they keep everything typed, passwords included.
    trace: 'off',
    video: 'off',
    screenshot: 'only-on-failure',
  },
  // The first run makes the admin account on a fresh copy; the journeys and
  // the width check sign in with it, and one failing doesn't skip the other.
  // On a copy that has people already: --project widths --no-deps.
  projects: [
    { name: 'first-run', testMatch: 'first-run.e2e.js' },
    { name: 'journeys', testMatch: 'journeys.e2e.js', dependencies: ['first-run'] },
    { name: 'widths', testMatch: 'widths.e2e.js', dependencies: ['first-run'] },
  ],
});
