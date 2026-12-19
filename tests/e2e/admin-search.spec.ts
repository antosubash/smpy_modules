import { expect, type Locator, type Page, test } from '@playwright/test';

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

/**
 * Load the search page for `q` until `sourceId` lists `text`. Indexing is
 * eventually consistent: in eager mode each query drains the outbox, and an
 * entry that loses a SQLite write race (simple_module_python#1407) stays
 * queued for the next drain, so one page load can miss it. Retrying the
 * search, not only the DOM assertion, waits for that next drain.
 */
async function searchUntil(page: Page, q: string, hits: Locator, text: string) {
  await expect(async () => {
    await page.goto(`${SEARCH}?q=${q}`, { timeout: 5_000 });
    await expect(hits).toContainText(text, { timeout: 3_000 });
  }).toPass({ timeout: 20_000 });
}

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

    await searchUntil(page, term, hitsForSource(page, 'articles'), `Article about ${term}`);
    await searchUntil(page, term, hitsForSource(page, 'pages'), `Page about ${term}`);
    await expect(hitsForSource(page, 'articles')).toContainText(`Article about ${term}`);
    await expect(hitsForSource(page, 'pages')).not.toContainText(`Article about ${term}`);
  });

  test('searches body text, not just titles', async ({ page }) => {
    await login(page);
    const term = `bodyterm${Date.now().toString(36)}`;
    await makePage(page, 'A page with an unrelated title', `Something about ${term} inside`);

    const hit = hitsForSource(page, 'pages').first();
    await searchUntil(page, term, hit, 'unrelated title');
    await expect(hit).toContainText(term);
  });

  test('a category matches its articles', async ({ page }) => {
    await login(page);
    const category = `Cat${Date.now().toString(36)}`;
    await makeArticle(page, 'Titled nothing like the category', category);

    await searchUntil(
      page,
      category,
      hitsForSource(page, 'articles'),
      'Titled nothing like the category',
    );
  });

  test('the source tabs narrow results to one kind', async ({ page }) => {
    await login(page);
    const term = `filt${Date.now().toString(36)}`;
    await makeArticle(page, `Article ${term}`, 'Research');
    await makePage(page, `Page ${term}`);

    await searchUntil(page, term, hitsForSource(page, 'articles'), `Article ${term}`);
    await searchUntil(page, term, hitsForSource(page, 'pages'), `Page ${term}`);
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
    await searchUntil(page, term, hitsForSource(page, 'pages'), `Linkable ${term}`);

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

test.describe('Public search', () => {
  test('public search page renders without authentication and handles empty and query states', async ({
    page,
  }) => {
    await page.goto('/search/');

    await expect(page.getByRole('heading', { name: 'Search' })).toBeVisible();
    await expect(page.getByTestId('public-search-input')).toBeVisible();
    await expect(page.getByTestId('public-search-empty')).toBeVisible();
    await expect(page.getByTestId('search-index-status-panel')).toHaveCount(0);

    const unmatchable = uniqueSlug('zzznomatch').replaceAll('-', '');
    await page.getByTestId('public-search-input').fill(unmatchable);
    const [searchResponse] = await Promise.all([
      page.waitForResponse(
        (r) =>
          new URL(r.url()).pathname === '/api/search/public' &&
          new URL(r.url()).searchParams.get('q') === unmatchable &&
          r.request().method() === 'GET',
      ),
      page.getByTestId('public-search-submit').click(),
    ]);
    expect(searchResponse.status()).toBe(200);

    await expect(page.getByTestId('public-search-no-results')).toBeVisible();
  });
});
