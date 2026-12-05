import { expect, test } from '@playwright/test';

import { login, moduleCsrfHeader } from './helpers';

// The inbox end to end. The host's `demo.approval` workflow (host/demo_workflows.py)
// notifies whoever starts a run with a link to its page. The e2e host runs Celery
// eager with SM_WORKFLOWS_DEMO_SLEEP_SECONDS=0 (scripts/e2e_env.mjs), so the
// `notify` step runs on a background thread soon after the start.

const WORKFLOWS_API = '/api/workflows';
const API = '/api/notifications';
const RUN_PAGE = /\/admin\/workflows\/(?!approve)[^/?#]+$/;
const TITLE = 'Demo approval requested';

test.describe('Notifications', () => {
  test('a demo run notifies its starter; opening it reads it; email preference persists', async ({
    page,
  }) => {
    // SQLite writes while a run advances can wait out a lock (simple_module_python#1378).
    test.setTimeout(120_000);
    await login(page);
    const csrf = await moduleCsrfHeader(page, '/admin/workflows/');

    // Earlier specs may have left notifications for the same admin: start clean.
    const cleared = await page.request.post(`${API}/read-all`, { headers: csrf });
    expect(cleared.ok()).toBe(true);

    const started = await page.request.post(`${WORKFLOWS_API}/demo/start`, { headers: csrf });
    expect(started.status()).toBe(200);

    await expect
      .poll(
        async () => {
          const res = await page.request.get(`${API}?unread=true`);
          return ((await res.json()).items as unknown[]).length;
        },
        { timeout: 60_000 },
      )
      .toBe(1);

    await page.goto('/notifications');
    await expect(page.getByRole('heading', { name: 'Notifications (1 unread)' })).toBeVisible();
    const item = page.locator('button[data-item]', { hasText: TITLE });
    await expect(item).toHaveAttribute('data-unread', 'true');

    await item.click();
    await expect(page).toHaveURL(RUN_PAGE);
    await expect(page.getByRole('heading', { name: 'demo.approval' })).toBeVisible();

    await page.goto('/notifications');
    await expect(page.getByRole('heading', { name: 'Notifications', exact: true })).toBeVisible();
    await expect(page.locator('button[data-item]', { hasText: TITLE })).toHaveAttribute(
      'data-unread',
      'false',
    );

    await page.goto('/notifications/preferences');
    const off = page.getByRole('radio', { name: 'No email' });
    await expect(off).toBeEnabled();
    await off.check();
    await page.getByRole('button', { name: 'Save' }).click();
    await expect(page.getByText('Settings saved.')).toBeVisible();

    await page.reload();
    await expect(page.getByRole('radio', { name: 'No email' })).toBeChecked();
  });
});
