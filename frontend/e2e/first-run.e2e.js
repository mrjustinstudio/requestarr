// On a fresh Requestarr (empty data folder): the first run makes the made-up
// admin account. The journeys and the width check both sign in with it, so
// they run after this (playwright.config.js), and one failing doesn't skip
// the other.
import { expect, test } from '@playwright/test';
import { PASS, USER, noViolations } from './axe.js';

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
