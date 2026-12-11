import { expect, test } from '@playwright/test';

import { login, moduleCsrfHeader } from './helpers';

// The emailed approval link end to end: the demo start (API) returns the link
// a workflow would mail, the page shows the request, Approve completes the run,
// and the spent link then says it is no longer valid. The e2e host runs the
// demo with SM_WORKFLOWS_DEMO_SLEEP_SECONDS=0 (scripts/e2e_env.mjs), so the run
// reaches its wait on a background thread soon after the start.

const API = '/api/workflows';

test.describe('Workflows: approval link', () => {
  test('an admin opens the emailed link, approves, and the link is then spent', async ({
    page,
  }) => {
    test.setTimeout(120_000);
    await login(page);
    const csrf = await moduleCsrfHeader(page, '/admin/workflows/');

    const started = await page.request.post(`${API}/demo/start`, { headers: csrf });
    expect(started.status()).toBe(200);
    const { run_id: runId, approval_path: approvalPath } = (await started.json()) as {
      run_id: string;
      approval_path: string;
    };
    expect(approvalPath).toContain('/admin/workflows/approve?t=');

    const runUrl = `${API}/runs/${encodeURIComponent(runId)}`;
    await expect
      .poll(async () => (await (await page.request.get(runUrl)).json()).run.status, {
        timeout: 30_000,
      })
      .toBe('waiting');

    await page.goto(approvalPath);
    await expect(page.getByRole('heading', { name: 'demo.approval' })).toBeVisible();
    await expect(page.getByText('Role admin')).toBeVisible();
    await page.getByLabel('Note (optional)').fill('Approved by link');
    await page.getByRole('button', { name: 'Approve' }).click();
    // On SQLite the eager task handlers can wait out a 5 s lock while another
    // request writes (simple_module_python#1378), so the answer may take over 10 s.
    await expect(page.getByText('Your answer was delivered.')).toBeVisible({ timeout: 30_000 });
    await expect(page.getByRole('button', { name: 'Approve' })).toHaveCount(0);

    // Navigating away via Inertia ("View run") and going Back preserves the answered state.
    await page.getByRole('link', { name: 'View run' }).click();
    await expect(page).toHaveURL(new RegExp(`/admin/workflows/${runId}$`));
    await page.goBack();
    await expect(page.getByText('Your answer was delivered.')).toBeVisible();
    await expect(page.getByRole('button', { name: 'Approve' })).toHaveCount(0);

    // A second visit (another tab, a forwarded mail): the token is spent.
    await page.goto(approvalPath);
    await expect(page.getByRole('heading', { name: 'This link is no longer valid' })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Approve' })).toHaveCount(0);

    await expect
      .poll(async () => (await (await page.request.get(runUrl)).json()).run.status, {
        timeout: 30_000,
      })
      .toBe('completed');
    const body = await (await page.request.get(runUrl)).json();
    expect(body.run.output).toEqual({ approved: true, note: 'Approved by link' });
  });
});
