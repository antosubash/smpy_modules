import { expect, test } from '@playwright/test';

import { login } from './helpers';

test('a diagnostics ping updates both open pages', async ({ context, page }) => {
  await login(page);
  await page.goto('/admin/realtime/');
  const second = await context.newPage();
  await second.goto('/admin/realtime/');

  for (const tab of [page, second]) {
    const status = tab.getByTestId('realtime-status');
    await expect(status).toHaveAttribute('data-status', 'open');
    await expect(status).toHaveText('Open');
  }

  const pings = page.getByTestId('realtime-pings');
  const initial = Number(await pings.textContent());
  const expected = String(initial + 1);
  await expect(second.getByTestId('realtime-pings')).toHaveText(String(initial));

  await page.bringToFront();
  await page.getByTestId('realtime-send').click();
  await expect(pings).toHaveText(expected);

  // The hook can defer invalidations while the tab is hidden.
  await second.bringToFront();
  await expect(second.getByTestId('realtime-pings')).toHaveText(expected);
});
