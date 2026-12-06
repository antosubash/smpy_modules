import { expect, test } from '@playwright/test';

import { login } from './helpers';

test.describe('Workspace Assistant (Chat)', () => {
  test.beforeEach(async ({ page }) => {
    await login(page);
  });

  test('loads /chat/ via sidebar link and returns 200 from /api/chat/context', async ({ page }) => {
    await page.goto('/dashboard/');
    const navLink = page.getByRole('link', { name: 'Assistant' });
    await expect(navLink).toBeVisible();
    await navLink.click();

    await expect(page).toHaveURL(/\/chat\/?$/);
    await expect(page.getByRole('heading', { name: 'Workspace Assistant' })).toBeVisible();
    await expect(page.getByTestId('chat-panel')).toBeVisible();

    const ctx = await page.request.get('/api/chat/context');
    expect(ctx.status()).toBe(200);
    const body = (await ctx.json()) as {
      agent_id: string;
      drawer_enabled: boolean;
      providers: unknown[];
    };
    expect(body.agent_id).toBe('chat.assistant');
    expect(Array.isArray(body.providers)).toBe(true);
  });

  test('shows floating drawer on other admin pages and hides it on /chat/', async ({ page }) => {
    await page.goto('/admin/ai/');

    const trigger = page.getByTestId('chat-drawer-trigger');
    await expect(trigger).toBeVisible();
    await trigger.click();

    const drawer = page.getByTestId('chat-drawer');
    await expect(drawer).toBeVisible();
    await expect(drawer.getByTestId('chat-panel')).toBeVisible();

    await drawer.getByTestId('chat-drawer-fullpage-link').click();
    await expect(page).toHaveURL(/\/chat\/?$/);
    await expect(page.getByTestId('chat-drawer-trigger')).toHaveCount(0);
    await expect(page.getByTestId('chat-drawer')).toHaveCount(0);
  });
});
