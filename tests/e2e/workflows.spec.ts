import { expect, type Page, test } from '@playwright/test';

import { login, moduleCsrfHeader } from './helpers';

// The host's `demo.approval` workflow (host/demo_workflows.py) end to end: the
// e2e host runs Celery eager with SM_WORKFLOWS_DEMO_SLEEP_SECONDS=0
// (scripts/e2e_env.mjs), so starting the run carries it through `prepare` and
// `pause` to its `approval` wait on a background thread, and approving it
// carries it to the end; the run page reloads itself while the run moves. Each
// click starts a run of its own, so the spec needs nothing from another file.

const RUN_URL = /\/admin\/workflows\/(?!$)[^/?#]+$/;
const TIMELINE = ['prepare', 'pause', 'token:approval', 'notify', 'approval'];

/** Start the demo from the runs list: a dialog keeps the approval link; open the run. */
async function startDemoRun(page: Page) {
  await page.goto('/admin/workflows/');
  await page.getByRole('button', { name: 'Start demo run' }).click();
  const dialog = page.getByRole('dialog', { name: 'Demo run started' });
  await expect(dialog.getByRole('textbox')).toHaveValue(/\/admin\/workflows\/approve\?t=/);
  await dialog.getByRole('link', { name: 'View run' }).click();
  await expect(page).toHaveURL(RUN_URL);
}

test.describe('Workflows: demo approval', () => {
  test('an admin starts the demo run, approves it and sees it completed', async ({ page }) => {
    // The slow SQLite writes below (simple_module_python#1378) can eat the default 60 s.
    test.setTimeout(120_000);
    await login(page);
    await page.goto('/admin/workflows/');
    await expect(page.getByRole('heading', { name: 'Workflow runs' })).toBeVisible();

    await startDemoRun(page);
    const runId = decodeURIComponent(new URL(page.url()).pathname.split('/').pop() ?? '');
    await expect(page.getByRole('heading', { name: 'demo.approval' })).toBeVisible();

    const timeline = page.getByTestId('step-timeline');
    const rows = timeline.locator('tbody tr');
    await expect(rows).toHaveCount(TIMELINE.length);

    const waits = page.getByTestId('waits-panel');
    await expect(waits.getByText('Role admin', { exact: false })).toBeVisible();
    await waits.getByLabel('Note (optional)').fill('Looks good');
    await waits.getByRole('button', { name: 'Approve' }).click();

    // On SQLite the framework's eager TaskExecution handlers write on the
    // request's loop and can each wait out a 5 s lock while another request
    // writes (simple_module_python#1378), so the answer may take over 10 s.
    // The "delivered" notice clears as soon as the run moves on, so wait for the
    // form to go and the answered wait instead of the notice.
    await expect(waits.getByRole('button', { name: 'Approve' })).toHaveCount(0);
    await expect(waits.getByText(/^Answered /)).toBeVisible({ timeout: 30_000 });

    await expect(rows).toHaveCount(TIMELINE.length);
    for (const [index, name] of TIMELINE.entries()) {
      const row = rows.nth(index);
      await expect(row.getByRole('cell').nth(1)).toHaveText(name);
      await expect(row.getByText('Completed', { exact: true })).toBeVisible();
    }
    // Four completed steps plus the run's own status badge.
    await expect(page.getByText('Completed', { exact: true })).toHaveCount(TIMELINE.length + 1);
    await expect(page.getByText('"note": "Looks good"')).toBeVisible();

    const detail = await page.request.get(`/api/workflows/runs/${encodeURIComponent(runId)}`);
    expect(detail.status()).toBe(200);
    const body = await detail.json();
    expect(body.run.status).toBe('completed');
    expect(body.run.output).toEqual({ approved: true, note: 'Looks good' });
  });

  test('cancel asks first, then closes the open wait', async ({ page }) => {
    test.setTimeout(120_000);
    await login(page);
    await startDemoRun(page);
    const waits = page.getByTestId('waits-panel');
    await expect(waits.getByText('Open', { exact: true })).toBeVisible({ timeout: 30_000 });

    await page.getByRole('button', { name: 'Cancel run' }).click();
    const confirm = page.getByRole('alertdialog', { name: 'Cancel this run?' });
    await confirm.getByRole('button', { name: 'Cancel run' }).click();

    await expect(page.getByText('Run cancelled.')).toBeVisible({ timeout: 30_000 });
    await expect(waits.getByText('Closed', { exact: true })).toBeVisible({ timeout: 30_000 });
    await expect(waits.getByText('Expired', { exact: true })).toHaveCount(0);
  });
});

// The definitions page end to end: with one demo run started, `demo.approval`
// is listed with a run count, and "View runs" opens the runs list filtered to it.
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

// The "My approvals" inbox end to end: a demo run parks on its admin-bound
// wait, the inbox lists it, Approve on that run's row delivers the answer and
// the run completes. Other runs may exist, so the row is picked by run id.
test.describe('Workflows: approvals inbox', () => {
  test('an admin approves a wait from the inbox and the run completes', async ({ page }) => {
    test.setTimeout(180_000);
    await login(page);
    const csrf = await moduleCsrfHeader(page, '/admin/workflows/');

    const started = await page.request.post('/api/workflows/demo/start', { headers: csrf });
    expect(started.status()).toBe(200);
    const { run_id: runId } = (await started.json()) as { run_id: string };

    const runUrl = `/api/workflows/runs/${encodeURIComponent(runId)}`;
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
