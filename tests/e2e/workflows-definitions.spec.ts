import { expect, test } from '@playwright/test';

import { login, moduleCsrfHeader } from './helpers';

// The definitions page end to end: with one demo run started, `demo.approval`
// is listed with a run count, and "View runs" opens the runs list filtered to it.
// The e2e host registers the demo definition (scripts/e2e_env.mjs).

test.describe('Workflows: definitions', () => {
  test('lists demo.approval with a count and links to its runs', async ({ page }) => {
    await login(page);
    const csrf = await moduleCsrfHeader(page, '/admin/workflows/');
    const started = await page.request.post('/api/workflows/demo/start', { headers: csrf });
    expect(started.status()).toBe(200);

    await page.goto('/admin/workflows/definitions');
    await expect(page.getByRole('heading', { name: 'Workflow definitions' })).toBeVisible();
    const row = page.locator('tr', { hasText: 'demo.approval' });
    await expect(row).toHaveCount(1);
    await expect(row.getByText(/^[1-9]\d*$/).first()).toBeVisible();

    await row.getByRole('link', { name: 'View runs' }).click();
    await expect(page).toHaveURL(/\/admin\/workflows\/\?name=demo\.approval/);
    await expect(page.getByRole('link', { name: 'demo.approval' }).first()).toBeVisible();
  });
});
