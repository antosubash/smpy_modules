import { expect, test } from '@playwright/test';

import { login } from './helpers';

test.describe('Search module (Admin & Public)', () => {
  test('admin search index page renders heading, search input, and index status panel', async ({
    page,
  }) => {
    await login(page);
    await page.goto('/admin/search/');

    await expect(page.getByRole('heading', { name: 'Search Index' })).toBeVisible();
    await expect(page.getByTestId('admin-search-input')).toBeVisible();
    await expect(page.getByTestId('search-index-status-panel')).toBeVisible();
    await expect(page.getByTestId('search-pause-toggle')).toBeVisible();
    await expect(page.getByTestId('search-reindex-button')).toBeVisible();

    const statusResp = await page.request.get('/api/search/status');
    expect(statusResp.status()).toBe(200);
  });

  test('public search page renders without authentication and handles empty and query states', async ({
    page,
  }) => {
    await page.goto('/search/');

    await expect(page.getByRole('heading', { name: 'Search' })).toBeVisible();
    await expect(page.getByTestId('public-search-input')).toBeVisible();
    await expect(page.getByTestId('public-search-empty')).toBeVisible();
    await expect(page.getByTestId('search-index-status-panel')).toHaveCount(0);

    const unmatchable = `zzznomatch${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`;
    const searchResponse = page.waitForResponse(
      (r) =>
        r.url().includes('/api/search/public?') &&
        r.url().includes(`q=${unmatchable}`) &&
        r.request().method() === 'GET',
    );
    await page.getByTestId('public-search-input').fill(unmatchable);
    await page.getByTestId('public-search-submit').click();
    expect((await searchResponse).status()).toBe(200);

    await expect(page.getByTestId('public-search-no-results')).toBeVisible();
  });
});
