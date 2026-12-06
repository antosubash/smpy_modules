import { expect, type Page, test } from '@playwright/test';

import { seedArticle } from './article-helpers';
import { login, moduleCsrfHeader, uniqueSlug } from './helpers';

/**
 * Unified admin search (`/admin/search/`), owned by `simple_module_search` (#399).
 *
 * Verifies that newly created pages and articles are indexed via the search
 * outbox and returned with source facets, body snippets, category matching,
 * source filtering, URL persistence, and sidebar navigation.
 */

const SEARCH = '/admin/search/';

async function makePage(page: Page, title: string, body = '') {
  const headers = await moduleCsrfHeader(page, '/pagebuilder/');
  const slug = uniqueSlug('srch');
  const created = await page.request.post('/api/pagebuilder/pages', {
    headers,
    data: {
      title,
      slug,
      draft_data: {
        root: { props: { title, width: 'full' } },
        content: body ? [{ type: 'Heading', props: { id: 'h1', text: body } }] : [],
        zones: {},
      },
    },
  });
  const { id } = (await created.json()) as { id: number };
  return { id, slug, headers };
}

async function makeArticle(page: Page, title: string, category: string) {
  const { articleId, slug } = await seedArticle(page, {
    prefix: 'search-article',
    title,
    category,
    publish: true,
  });
  return { id: articleId, slug };
}

const hitsForSource = (page: Page, sourceId: string) =>
  page.locator(`[data-testid="admin-search-hit"][data-source="${sourceId}"]`);

test.describe('Admin search', () => {
  test('renders the search heading and input', async ({ page }) => {
    await login(page);
    await page.goto(SEARCH);

    await expect(page.getByRole('heading', { name: 'Search Index', level: 1 })).toBeVisible();
    await expect(page.getByTestId('admin-search-input')).toBeVisible();
  });

  test('finds an article and a page under their own sources', async ({ page }) => {
    await login(page);
    const term = `zeph${Date.now().toString(36)}`;
    await makeArticle(page, `Article about ${term}`, 'Research');
    await makePage(page, `Page about ${term}`);

    await page.goto(`${SEARCH}?q=${term}`);

    await expect(hitsForSource(page, 'articles')).toContainText(`Article about ${term}`);
    await expect(hitsForSource(page, 'pages')).toContainText(`Page about ${term}`);
    await expect(hitsForSource(page, 'pages')).not.toContainText(`Article about ${term}`);
  });

  test('searches body text, not just titles', async ({ page }) => {
    await login(page);
    const term = `bodyterm${Date.now().toString(36)}`;
    await makePage(page, 'A page with an unrelated title', `Something about ${term} inside`);

    await page.goto(`${SEARCH}?q=${term}`);

    const hit = hitsForSource(page, 'pages').first();
    await expect(hit).toContainText('unrelated title');
    await expect(hit).toContainText(term);
  });

  test('a category matches its articles', async ({ page }) => {
    await login(page);
    const category = `Cat${Date.now().toString(36)}`;
    await makeArticle(page, 'Titled nothing like the category', category);

    await page.goto(`${SEARCH}?q=${category}`);

    await expect(hitsForSource(page, 'articles')).toContainText('Titled nothing like the category');
  });

  test('the source tabs narrow results to one kind', async ({ page }) => {
    await login(page);
    const term = `filt${Date.now().toString(36)}`;
    await makeArticle(page, `Article ${term}`, 'Research');
    await makePage(page, `Page ${term}`);

    await page.goto(`${SEARCH}?q=${term}`);
    await expect(hitsForSource(page, 'pages')).toBeVisible();

    await page.getByRole('tab', { name: /^Articles \(\d+\)$/ }).click();
    await expect(hitsForSource(page, 'articles')).toBeVisible();
    await expect(hitsForSource(page, 'pages')).toHaveCount(0);
  });

  test('a search that matches nothing says so', async ({ page }) => {
    await login(page);
    await page.goto(`${SEARCH}?q=zzz-nothing-matches-zzz`);

    await expect(page.getByText('No matching documents found.')).toBeVisible();
  });

  test('the query lives in the URL, so a search is linkable', async ({ page }) => {
    await login(page);
    const term = `link${Date.now().toString(36)}`;
    await makePage(page, `Linkable ${term}`);

    await page.goto(SEARCH);
    await page.getByTestId('admin-search-input').fill(term);
    await expect(page).toHaveURL(new RegExp(`[?&]q=${term}`));
    await expect(hitsForSource(page, 'pages')).toHaveCount(1);
    await expect(hitsForSource(page, 'pages')).toContainText(`Linkable ${term}`);

    await page.reload();
    await expect(hitsForSource(page, 'pages')).toHaveCount(1);
    await expect(hitsForSource(page, 'pages')).toContainText(`Linkable ${term}`);
  });

  test('is reachable from the sidebar', async ({ page }) => {
    await login(page);
    // Search index sits in the admin sidebar's System group.
    await page.goto('/admin/');

    await page.locator('aside').getByRole('link', { name: 'Search index' }).click();

    await expect(page).toHaveURL(/\/admin\/search\/$/);
  });
});
