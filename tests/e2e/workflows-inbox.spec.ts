import { expect, test } from '@playwright/test';

import { login, moduleCsrfHeader } from './helpers';

// The "My approvals" inbox end to end: a demo run parks on its admin-bound
// wait, the inbox lists it, Approve on that run's row delivers the answer and
// the run completes. Other runs may exist, so the row is picked by run id.
// The e2e host runs the demo with SM_WORKFLOWS_DEMO_SLEEP_SECONDS=0
// (scripts/e2e_env.mjs).

const API = '/api/workflows';

test.describe('Workflows: approvals inbox', () => {
  test('an admin approves a wait from the inbox and the run completes', async ({ page }) => {
    test.setTimeout(180_000);
    await login(page);
    const csrf = await moduleCsrfHeader(page, '/admin/workflows/');

    const started = await page.request.post(`${API}/demo/start`, { headers: csrf });
    expect(started.status()).toBe(200);
    const { run_id: runId } = (await started.json()) as { run_id: string };

    const runUrl = `${API}/runs/${encodeURIComponent(runId)}`;
    // The in-process scheduler wakes the demo from its (zero-length) sleep; on a
    // busy CI runner with SQLite (#545) that can take well over 30 s.
    await expect
      .poll(async () => (await (await page.request.get(runUrl)).json()).run.status, {
        timeout: 60_000,
      })
      .toBe('waiting');

    await page.goto('/admin/workflows/inbox');
    await expect(page.getByRole('heading', { name: 'My approvals' })).toBeVisible();
    const row = page.locator('tr', { has: page.locator(`a[href="/admin/workflows/${runId}"]`) });
    await expect(row).toHaveCount(1);
    await expect(row.getByText('Role admin')).toBeVisible();
    await row.getByLabel('Note (optional)').fill('Approved from the inbox');
    await row.getByRole('button', { name: 'Approve' }).click();
    // On SQLite the eager task handlers can wait out a 5 s lock while another
    // request writes (simple_module_python#1378), so the answer may take over 10 s.
    await expect(page.getByText('Your answer was delivered.')).toBeVisible({ timeout: 30_000 });
    await expect(row).toHaveCount(0);

    await expect
      .poll(async () => (await (await page.request.get(runUrl)).json()).run.status, {
        timeout: 30_000,
      })
      .toBe('completed');
    const body = await (await page.request.get(runUrl)).json();
    expect(body.run.output).toEqual({ approved: true, note: 'Approved from the inbox' });
  });
});
