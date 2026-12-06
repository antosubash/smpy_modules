import { expect, type Locator, type Page } from '@playwright/test';

import { TEST_ADMIN_EMAIL, TEST_ADMIN_PASSWORD } from '../../playwright.config';

/**
 * Click an action guarded by `ConfirmDialog` and confirm it.
 *
 * These used to be `window.confirm`, driven with `page.once('dialog', …)`.
 * They are Radix alert dialogs now: the trigger and the confirm button carry
 * the same label, so the confirm has to be scoped to the dialog itself.
 */
export async function clickAndConfirm(
  page: Page,
  trigger: Locator,
  label: RegExp | string = /^delete$/i,
  /** Runs against the open dialog before confirming — content assertions. */
  assertDialog?: (dialog: Locator) => Promise<void>,
) {
  await trigger.click();
  const dialog = page.getByRole('alertdialog');
  await expect(dialog).toBeVisible();

  // Runs against the dialog as it first appears — before any phrase is typed,
  // so an assertion about the locked state still sees it locked.
  await assertDialog?.(dialog);

  // A high-blast-radius confirmation asks for a phrase to be typed before it
  // unlocks. This helper is used for teardown, where the friction is not what
  // is under test, so it reads the phrase the dialog is asking for and types
  // it. That the gate EXISTS is asserted directly by the tests that care —
  // trash.spec.ts for purge, page-list-delete.spec.ts for a published delete — so
  // satisfying it here cannot hide its absence.
  //
  // Scoped to the phrase label, not just any <code>: the published-delete
  // description carries a <code>/p/{slug}</code> of its own, and typing that
  // would never unlock anything.
  const phrase = dialog.locator('label[for="confirm-dialog-phrase"] code');
  if (await phrase.count()) {
    await dialog
      .locator('#confirm-dialog-phrase')
      .fill(((await phrase.textContent()) ?? '').trim());
  }

  await dialog.getByRole('button', { name: label }).click();
  await expect(dialog).toHaveCount(0);
}

/**
 * The framework CSRF token (`RequiresCsrf`) every module's admin API checks —
 * pagebuilder, news, records and ai (#110, #111, #126). One token per session,
 * and every signed-in page carries it as the framework's `csrfToken` Inertia
 * prop (#342), so any of those screens gives the header for a write to any of
 * the APIs.
 *
 * Read off the server-rendered page through `page.request`, which shares the
 * logged-in context's cookie jar, so the browser tab stays where it was.
 */
export async function moduleCsrfHeader(
  page: Page,
  view:
    | '/admin/news/'
    | '/admin/records/'
    | '/admin/images/'
    | '/pagebuilder/'
    | '/admin/ai/'
    | '/admin/billing/usage'
    | '/admin/newsletter/'
    | '/admin/events/calendars'
    | '/admin/events/list'
    | '/admin/workflows/' = '/admin/news/',
): Promise<Record<string, string>> {
  const html = await (await page.request.get(view)).text();
  const json = html.match(/<script data-page="app" type="application\/json">([^<]*)<\/script>/);
  expect(json, `expected the Inertia page JSON on ${view}`).toBeTruthy();
  const token = (JSON.parse(json?.[1] ?? '{}') as { props?: { csrfToken?: string } }).props
    ?.csrfToken;
  expect(token, `expected a csrfToken prop on ${view}`).toBeTruthy();
  return { 'X-CSRF-Token': token ?? '' };
}

/**
 * Publish from the editor through the note dialog that replaced the
 * publish prompt. An empty `note` publishes without recording one.
 */
export async function publishWithNote(page: Page, note = '') {
  await page.getByRole('button', { name: /^publish$/i }).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog).toBeVisible();
  if (note) await dialog.getByRole('textbox').fill(note);
  await dialog.getByRole('button', { name: /^publish$/i }).click();
  await expect(dialog).toHaveCount(0);
}

/** Open the publish dialog and back out of it — nothing should be published. */
export async function cancelPublish(page: Page) {
  await page.getByRole('button', { name: /^publish$/i }).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog).toBeVisible();
  await dialog.getByRole('button', { name: /^cancel$/i }).click();
  await expect(dialog).toHaveCount(0);
}

export const ADMIN_EMAIL = TEST_ADMIN_EMAIL;
export const ADMIN_PASSWORD = TEST_ADMIN_PASSWORD;

export async function login(
  page: Page,
  { email = ADMIN_EMAIL, password = ADMIN_PASSWORD }: { email?: string; password?: string } = {},
) {
  await page.goto('/users/login');
  await expect(page.getByRole('heading', { name: 'Sign in' })).toBeVisible();
  await page.getByLabel('Email').fill(email);
  await page.getByLabel('Password', { exact: true }).fill(password);
  await Promise.all([
    page.waitForURL((url) => !url.pathname.startsWith('/users/login'), { timeout: 15_000 }),
    page.getByRole('button', { name: 'Sign in', exact: true }).click(),
  ]);
}

export async function logout(page: Page) {
  // The session is cleared via POST /api/users/auth/logout. We hit the
  // logout view route (/users/logout) which clears the cookie + session.
  await page.request.post('/users/logout', {
    headers: { 'content-type': 'application/x-www-form-urlencoded' },
  });
}

export function uniqueSlug(prefix = 'e2e-page') {
  return `${prefix}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`;
}

/** Create a pagebuilder page through the API (optionally published) and return its id. */
export async function makePage(
  page: Page,
  { slug, publish = false, blocks = [] as unknown[], name = '' },
): Promise<number> {
  const headers = await moduleCsrfHeader(page, '/pagebuilder/');
  const created = await page.request.post('/api/pagebuilder/pages', {
    headers,
    data: {
      title: name || `QA ${slug}`,
      slug,
      draft_data: {
        root: { props: { title: name || `QA ${slug}`, width: 'full' } },
        content: blocks,
        zones: {},
      },
    },
  });
  expect(created.status(), await created.text()).toBe(201);
  const id = (await created.json()).id as number;
  if (publish) {
    const published = await page.request.post(`/api/pagebuilder/pages/${id}/publish`, {
      headers,
      data: {},
    });
    expect(published.ok(), await published.text()).toBeTruthy();
  }
  return id;
}
