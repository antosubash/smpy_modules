import { expect, test } from '@playwright/test';

import { login } from './helpers';

test.describe('Webhooks admin console', () => {
  test('full endpoint lifecycle, secret rotation, test event, and delivery inspection', async ({
    page,
  }) => {
    const consoleErrors: string[] = [];
    const pageErrors: string[] = [];
    const serverErrors: string[] = [];

    page.on('console', (msg) => {
      if (msg.type() === 'error') consoleErrors.push(msg.text());
    });
    page.on('pageerror', (err) => pageErrors.push(String(err)));
    page.on('response', (res) => {
      if (res.status() >= 500) serverErrors.push(`${res.status()} ${res.url()}`);
    });

    await login(page);
    await page.goto('/admin/webhooks/');

    await expect(page.getByRole('heading', { name: 'Webhooks' })).toBeVisible();
    await expect(page.getByRole('button', { name: 'New endpoint' })).toBeVisible();

    // Create a new endpoint and verify copy-once signing secret banner.
    await page.getByRole('button', { name: 'New endpoint' }).click();
    const formDialog = page.getByTestId('endpoint-form-dialog');
    await expect(formDialog).toBeVisible();
    await formDialog.getByLabel('Name').fill('QA Orders Hook');
    await formDialog.getByLabel('Endpoint URL').fill('https://1.1.1.1/webhook');
    // Nothing is subscribed until it is ticked, and siblings' domain events are offered.
    await expect(formDialog.getByRole('checkbox', { name: /records\.created/ })).not.toBeChecked();
    await formDialog.getByRole('checkbox', { name: /webhooks\.test/ }).check();
    // The long event rows must not push Save off a phone screen.
    const desktop = page.viewportSize();
    await page.setViewportSize({ width: 375, height: 812 });
    await expect(formDialog.getByRole('button', { name: 'Save' })).toBeInViewport({ ratio: 1 });
    if (desktop) await page.setViewportSize(desktop);
    await formDialog.getByRole('button', { name: 'Save' }).click();

    const banner = page.getByTestId('secret-once-banner');
    await expect(banner).toBeVisible();
    const firstSecret = (await page.getByTestId('signing-secret-value').textContent()) ?? '';
    expect(firstSecret.startsWith('whsec_')).toBe(true);
    await banner.getByRole('button', { name: 'Dismiss' }).click();
    await expect(banner).toBeHidden();

    // Verify row is rendered and toggle Disable -> Enable.
    const row = page.locator('tr', { hasText: 'QA Orders Hook' });
    await expect(row).toBeVisible();
    await row.getByRole('button', { name: 'Disable' }).click();
    await expect(row.getByText('Disabled', { exact: true })).toBeVisible();
    await row.getByRole('button', { name: 'Enable' }).click();
    await expect(row.getByText('Enabled', { exact: true })).toBeVisible();

    // Rotate secret via confirmation dialog and verify new secret differs.
    await row.getByRole('button', { name: 'Rotate secret' }).click();
    const confirmDialog = page.getByTestId('endpoint-confirm-dialog');
    await expect(confirmDialog).toContainText('QA Orders Hook');
    await confirmDialog.getByRole('button', { name: 'Rotate secret' }).click();
    await expect(banner).toBeVisible();
    const rotatedSecret = (await page.getByTestId('signing-secret-value').textContent()) ?? '';
    expect(rotatedSecret.startsWith('whsec_')).toBe(true);
    expect(rotatedSecret).not.toBe(firstSecret);
    await banner.getByRole('button', { name: 'Dismiss' }).click();

    // Queue a test event and inspect it in the Delivery log tab.
    await row.getByRole('button', { name: 'Send test' }).click();
    await page.getByRole('button', { name: 'Delivery log' }).click();
    await expect(page.getByLabel('Status')).toBeVisible();

    const deliveryRow = page.locator('tr', { hasText: 'webhooks.test' }).first();
    await expect(deliveryRow).toBeVisible();
    await deliveryRow.getByRole('button', { name: 'Inspect' }).click();

    const detailModal = page.getByTestId('delivery-detail-modal');
    await expect(detailModal).toBeVisible();
    await expect(detailModal).toContainText('webhooks.test');
    await page.keyboard.press('Escape');
    await expect(detailModal).toBeHidden();

    // Switch back to Endpoints, test Delete cancel then Delete confirm.
    await page.getByRole('button', { name: 'Endpoints' }).click();
    await row.getByRole('button', { name: 'Delete' }).click();
    await expect(confirmDialog).toContainText('QA Orders Hook');
    await confirmDialog.getByRole('button', { name: 'Cancel' }).click();
    await expect(row).toBeVisible();

    await row.getByRole('button', { name: 'Delete' }).click();
    await confirmDialog.getByRole('button', { name: 'Delete' }).click();
    await expect(row).toBeHidden();

    expect(consoleErrors).toEqual([]);
    expect(pageErrors).toEqual([]);
    expect(serverErrors).toEqual([]);
  });
});
