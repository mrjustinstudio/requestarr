// Shared by the journeys and the first run: the made-up admin, and axe
// (WCAG 2.1 A and AA) on a page. Not a test file (no .e2e.js).
import { expect } from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';

export const USER = 'e2e-admin';
// Made once in playwright.config.js, the same in every worker.
export const PASS = process.env.E2E_PASS;
if (!PASS) throw new Error('E2E_PASS is not set: run the journeys with e2e/playwright.config.js');

// axe problems are soft, so a page with one still lets the journey go on to
// the next page; the test fails at its end.
export async function noViolations(page, where) {
  const result = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']).analyze();
  const lines = result.violations.map((v) => `${where}: ${v.id} (${v.impact}) ${v.nodes.length}× – ${v.help}`
    + `\n    ${v.nodes.slice(0, 3).map((n) => n.target.join(' ')).join('\n    ')}`);
  expect.soft(lines, lines.join('\n')).toEqual([]);
}
