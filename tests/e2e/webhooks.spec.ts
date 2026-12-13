import { expect, test } from '@playwright/test';

import { login } from './helpers';

test.describe('Webhooks admin console', () => {
  test('renders /admin/webhooks endpoints and delivery log tabs', async ({ page }) => {
    await login(page);
    await page.goto('/admin/webhooks/');

    await expect(page.getByRole('heading', { name: 'Webhooks' })).toBeVisible();
    await expect(page.getByRole('button', { name: 'New endpoint' })).toBeVisible();

    await page.getByRole('button', { name: 'Delivery log' }).click();
    await expect(page.getByLabel('Status')).toBeVisible();
  });
});
