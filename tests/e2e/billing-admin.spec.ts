import { expect, test } from '@playwright/test';

import { clickAndConfirm, login } from './helpers';

/**
 * Billing's platform-admin screens on the default (manual-provider) host:
 * create a plan through the editor, see the editor's own validation, archive
 * it, and check the Stripe secret is never echoed back.
 */

test.describe('Billing admin', () => {
  test.beforeEach(async ({ page }) => {
    await login(page);
  });

  test('create, validate and archive a plan', async ({ page }) => {
    const key = `team-${Date.now()}`;
    await page.goto('/admin/billing/plans');
    await expect(page.getByRole('heading', { name: 'Billing' })).toBeVisible();
    await expect(page.getByRole('cell', { name: /Free/ }).first()).toBeVisible();

    await page.getByRole('button', { name: 'New plan' }).click();
    const dialog = page.getByRole('dialog');
    await dialog.getByLabel('Key').fill(key);
    await dialog.getByLabel('Name').fill('Team E2E');
    await dialog.getByLabel('Pricing').selectOption('flat');
    await dialog.getByRole('button', { name: 'Create plan' }).click();
    await expect(dialog.getByRole('alert')).toHaveText(/needs at least one Stripe price/);

    await dialog.getByLabel('Stripe price ID (monthly)').fill(`price_${key}`);
    await dialog.getByLabel('Monthly amount (display)').fill('19');
    await dialog.getByRole('button', { name: /tenants\.seats/ }).click();
    await dialog.getByLabel('Limit for tenants.seats').fill('3');
    await dialog.getByRole('button', { name: 'Create plan' }).click();
    await expect(page.getByText('Plan created')).toBeVisible();
    await expect(dialog).toHaveCount(0);

    const row = page.getByRole('row', { name: new RegExp(key) });
    await expect(row).toContainText('€19.00 / month');
    await expect(row).toContainText('3');

    await clickAndConfirm(page, row.getByRole('button', { name: 'Archive' }), /^archive$/i);
    await expect(row).toContainText('Archived');
  });

  test('switching a draft to Free drops its paid-only fields', async ({ page }) => {
    const key = `starter-${Date.now()}`;
    await page.goto('/admin/billing/plans');
    await page.getByRole('button', { name: 'New plan' }).click();
    const dialog = page.getByRole('dialog');
    await dialog.getByLabel('Key').fill(key);
    await dialog.getByLabel('Name').fill('Starter E2E');
    await dialog.getByLabel('Pricing').selectOption('flat');
    await dialog.getByLabel('Stripe price ID (monthly)').fill(`price_${key}`);
    await dialog.getByLabel('Trial days').fill('7');
    await dialog.getByLabel('Sort order').fill('abc');
    await dialog.getByRole('button', { name: 'Create plan' }).click();
    await expect(dialog.getByRole('alert')).toHaveText(/Sort order must be a whole number/);

    await dialog.getByLabel('Sort order').fill('5');
    await dialog.getByLabel('Pricing').selectOption('free');
    await dialog.getByRole('button', { name: 'Create plan' }).click();
    await expect(page.getByText('Plan created')).toBeVisible();
    await expect(page.getByRole('row', { name: new RegExp(key) })).toContainText('Free');
  });

  test('subscriptions screen lists organisations under the manual provider', async ({ page }) => {
    await page.goto('/admin/billing/subscriptions');
    await expect(page.getByText(/Assign plans by hand; nobody is charged/)).toBeVisible();
    await expect(page.getByLabel('Status')).toBeVisible();
  });

  test('stripe secret is stored masked', async ({ page }) => {
    await page.goto('/admin/billing/connection');
    await expect(page.getByText('The manual provider is active')).toBeVisible();
    await expect(page.getByText(/\/billing\/webhooks\/stripe/)).toBeVisible();
    await page.getByLabel('Secret key (sk_…)').fill('sk_test_e2e_secret');
    await page.getByRole('button', { name: 'Save connection' }).click();
    await expect(page.getByText('Stripe connection saved')).toBeVisible();
    await page.reload();
    const field = page.getByLabel('Secret key (sk_…)');
    await expect(field).toHaveValue('');
    await expect(field).toHaveAttribute('placeholder', /leave blank to keep/);
    expect(await page.content()).not.toContain('sk_test_e2e_secret');
  });

  test('generic Settings saves both Stripe secrets without exposing them', async ({ page }) => {
    const errors: string[] = [];
    page.on('pageerror', (error) => errors.push(error.message));
    page.on('console', (message) => {
      if (message.type() === 'error') errors.push(message.text());
    });
    const secrets = {
      'Stripe secret key': 'sk_test_generic_settings_e2e',
      'Stripe webhook secret': 'whsec_generic_settings_e2e',
    };

    await page.goto('/admin/settings/');
    await page.getByRole('button', { name: /^Sm billing\b/ }).click();
    for (const [name, value] of Object.entries(secrets)) {
      const field = page.getByLabel(name, { exact: true });
      const editor = page.locator('fieldset').filter({ has: field });
      await editor.getByRole('button', { name: 'Set new value' }).click();
      await field.fill(value);
    }
    const saved = page.waitForResponse(
      (response) =>
        response.url().endsWith('/api/settings/modules/sm_billing') &&
        response.request().method() === 'PUT',
    );
    await page.getByRole('button', { name: 'Save', exact: true }).click();
    const response = await saved;
    expect(response.ok()).toBeTruthy();
    await expect(page.getByRole('status')).toHaveText('Settings saved');
    const body = await response.text();
    for (const value of Object.values(secrets)) expect(body).not.toContain(value);

    await page.reload();
    await page.getByRole('button', { name: /^Sm billing\b/ }).click();
    for (const name of Object.keys(secrets)) {
      await expect(page.getByLabel(name, { exact: true })).toHaveAttribute('type', 'password');
    }
    for (const value of Object.values(secrets)) expect(await page.content()).not.toContain(value);

    const connection = await page.request.get('/api/billing/admin/connection');
    expect(connection.ok()).toBeTruthy();
    expect(await connection.json()).toMatchObject({
      has_secret_key: true,
      has_webhook_secret: true,
    });
    await page.goto('/admin/billing/connection');
    await expect(page.getByLabel('Secret key (sk_…)')).toHaveValue('');
    expect(errors).toEqual([]);
  });

  test('cleared Stripe secrets can be replaced without reloading the page', async ({ page }) => {
    await page.goto('/admin/billing/connection');
    const secret = page.getByLabel('Secret key (sk_…)');
    const webhook = page.getByLabel('Webhook signing secret (whsec_…)');
    const removals = page.getByRole('checkbox', { name: 'Remove the stored value' });
    async function saveConnection() {
      const saved = page.waitForResponse(
        (response) =>
          response.url().endsWith('/api/billing/admin/connection') &&
          response.request().method() === 'PUT',
      );
      await page.getByRole('button', { name: 'Save connection' }).click();
      expect((await saved).ok()).toBeTruthy();
    }

    await secret.fill('sk_test_clear_e2e');
    await webhook.fill('whsec_clear_e2e');
    await saveConnection();
    await expect(removals).toHaveCount(2);
    await removals.nth(0).check();
    await removals.nth(1).check();
    await saveConnection();
    await expect(removals).toHaveCount(0);
    await expect(secret).toBeEnabled();
    await expect(webhook).toBeEnabled();

    await secret.fill('sk_test_replacement_e2e');
    await webhook.fill('whsec_replacement_e2e');
    await saveConnection();
    await expect(removals).toHaveCount(2);
    const connection = await page.request.get('/api/billing/admin/connection');
    expect(connection.ok()).toBeTruthy();
    expect(await connection.json()).toMatchObject({
      has_secret_key: true,
      has_webhook_secret: true,
    });
  });
});
