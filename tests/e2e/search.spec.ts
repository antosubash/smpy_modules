import { expect, test } from '@playwright/test';

import { login } from './helpers';

test.describe('Search module (Admin & Public)', () => {
  test('admin search index page renders heading, search input, and index status panel', async ({
    page,
  }) => {
    await login(page);
    await page.goto('/admin/search-index/');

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

    await page.getByTestId('public-search-input').fill('zzznomatchexpected');
    await page.getByTestId('public-search-submit').click();

    await expect(page.getByTestId('public-search-no-results')).toBeVisible();
  });
});
