// The main journeys, in order on one fresh Requestarr: the first run makes the
// admin account, then sign out and in, then every main page passes axe
// (WCAG 2.1 A and AA) in light, dark and on a phone. Made-up account only, and
// nothing is connected, so no page calls an outside service.
import { expect, test } from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';

const USER = 'e2e-admin';
// Made once in playwright.config.js, the same in every worker.
const PASS = process.env.E2E_PASS;
if (!PASS) throw new Error('E2E_PASS is not set: run the journeys with e2e/playwright.config.js');
const PAGES = ['/', '/search', '/requests', '/approvals', '/problems', '/alerts', '/account', '/users',
  '/settings', '/settings/connections', '/settings/sign-in', '/settings/requests', '/settings/roles',
  '/settings/email', '/settings/webhooks', '/settings/apps', '/system/status', '/system/tasks',
  '/system/backup', '/system/updates', '/system/events', '/system/logs', '/free-up', '/no-such-page'];

// Not serial: one worker still runs them in this order, but a journey that
// fails doesn't skip every one after it. axe problems are soft, so a page with
// one still lets the journey go on to the next page; the test fails at its end.

async function noViolations(page, where) {
  const result = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']).analyze();
  const lines = result.violations.map((v) => `${where}: ${v.id} (${v.impact}) ${v.nodes.length}× – ${v.help}`
    + `\n    ${v.nodes.slice(0, 3).map((n) => n.target.join(' ')).join('\n    ')}`);
  expect.soft(lines, lines.join('\n')).toEqual([]);
}

async function signIn(page) {
  await page.goto('/');
  await page.getByLabel('User name').fill(USER);
  await page.getByLabel('Password', { exact: true }).fill(PASS);
  await page.getByRole('button', { name: 'Sign in', exact: true }).click();
  await expect(page.getByLabel('User name')).toHaveCount(0);
}

// The page has drawn: no loading lines left and the fonts are in.
async function settled(page) {
  await page.waitForLoadState('networkidle');
  await page.evaluate(() => document.fonts.ready);
}

test('first run makes the admin account', async ({ page }) => {
  await page.goto('/');
  await expect(page.getByRole('heading', { name: 'Make your admin account' })).toBeVisible();
  await noViolations(page, 'first run');
  await page.getByLabel('User name').fill(USER);
  await page.getByLabel('Password', { exact: true }).fill(PASS);
  await page.getByLabel('Same password again').fill(PASS);
  await page.getByRole('button', { name: 'Make admin account' }).click();
  await expect(page.getByRole('navigation').first()).toBeVisible();
});

test('signing out and back in', async ({ page }) => {
  await signIn(page);
  await page.request.post('/api/auth/logout');
  await page.goto('/');
  await expect(page.getByRole('heading', { name: 'Sign in' })).toBeVisible();
  await noViolations(page, 'sign in');
  // A wrong password is refused with a message, not a crash.
  await page.getByLabel('User name').fill(USER);
  await page.getByLabel('Password', { exact: true }).fill('not-the-password');
  await page.getByRole('button', { name: 'Sign in', exact: true }).click();
  await expect(page.getByRole('alert')).toBeVisible();
  await signIn(page);
});

for (const scheme of ['light', 'dark']) {
  test(`main pages pass axe, ${scheme}`, async ({ page }) => {
    await signIn(page);
    await page.evaluate((m) => localStorage.setItem('requestarr.theme', m), scheme);
    for (const path of PAGES) {
      await page.goto(path);
      await settled(page);
      if (scheme === 'light') await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
      else await expect(page.locator('html')).not.toHaveAttribute('data-theme', 'light');
      await noViolations(page, `${path} (${scheme})`);
    }
  });
}

test('main pages pass axe on a phone, and nothing runs off the side', async ({ browser }) => {
  const context = await browser.newContext({ viewport: { width: 375, height: 812 }, isMobile: true, hasTouch: true });
  const page = await context.newPage();
  await signIn(page);
  for (const path of PAGES) {
    await page.goto(path);
    await settled(page);
    const wide = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    expect.soft(wide, `${path} is ${wide}px wider than the phone`).toBeLessThanOrEqual(1);
    await noViolations(page, `${path} (phone)`);
  }
  await context.close();
});

test('signing out from an admin page goes to the sign-in page without a refusal on the way', async ({ page }) => {
  await signIn(page);
  await page.goto('/system/status');
  await settled(page);
  let refused = false;
  await page.exposeFunction('sawRefusal', () => { refused = true; });
  await page.evaluate(() => {
    new MutationObserver(() => {
      if (document.body.innerText.includes('Only admins can open System')) window.sawRefusal();
    }).observe(document.body, { childList: true, subtree: true, characterData: true });
  });
  await page.getByRole('button', { name: /^Account menu/ }).click();
  await page.getByRole('menuitem', { name: 'Sign out' }).click();
  await expect(page.getByRole('heading', { name: 'Sign in' })).toBeVisible();
  expect(refused).toBe(false);
});

test('the page runs no inline script (CSP) and logs no errors', async ({ page }) => {
  const errors = [];
  page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()); });
  page.on('pageerror', (e) => errors.push(String(e)));
  await signIn(page);
  for (const path of ['/', '/requests', '/settings/connections', '/system/status']) {
    await page.goto(path);
    await settled(page);
  }
  const csp = (await page.request.get('/')).headers()['content-security-policy'] || '';
  expect(csp).toContain("script-src 'self'");
  expect(errors).toEqual([]);
});
