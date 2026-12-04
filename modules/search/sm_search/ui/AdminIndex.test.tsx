// @vitest-environment happy-dom
import * as React from 'react';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@inertiajs/react', () => ({
  Head: () => null,
  usePage: () => ({ props: { csrfToken: 'test-csrf-token' } }),
}));

vi.mock('@simple-module-py/ui/layouts/AuthenticatedLayout', () => ({
  AuthenticatedLayout: ({ children }: { children: React.ReactNode }) => <>{children}</>,
}));

import AdminIndex from '../pages/AdminIndex';

// `@simple-module-py/ui` is compiled against a global `React`.
(globalThis as unknown as { React: unknown }).React = React;
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function jsonResponse(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

describe('AdminIndex', () => {
  let root: Root | undefined;
  let host: HTMLDivElement | undefined;
  let fetchMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.startsWith('/api/search/status')) {
        return Promise.resolve(
          jsonResponse({
            total_documents: 12,
            public_documents: 8,
            embedded_documents: 4,
            pending_outbox: 1,
            failed_outbox: 0,
            indexing_paused: false,
            semantic_enabled: true,
            sources: [
              { source_id: 'news', label: 'News', label_key: 'news.label', count: 7 },
              { source_id: 'pages', label: 'Pages', label_key: 'pages.label', count: 5 },
            ],
          }),
        );
      }
      if (url.startsWith('/api/search/pause') && init?.method === 'POST') {
        return Promise.resolve(jsonResponse({ indexing_paused: true }));
      }
      if (url.startsWith('/api/search/reindex') && init?.method === 'POST') {
        return Promise.resolve(jsonResponse({ status: 'queued', sources: ['news', 'pages'] }));
      }
      const parsed = new URL(url, 'http://localhost');
      const source = parsed.searchParams.get('source');
      const hits =
        source === 'pages'
          ? [
              {
                source_id: 'pages',
                doc_id: 'p1',
                locale: 'en',
                title: 'About Page',
                snippet: 'Plain text about snippet',
                url: '/about',
                admin_url: '/admin/pages/p1',
                visibility: 'public',
                is_published: true,
                score: 1.0,
                facets: {},
                sort_date: null,
              },
            ]
          : [
              {
                source_id: 'news',
                doc_id: 'n1',
                locale: 'en',
                title: 'Launch Announcement',
                snippet: 'Plain text news snippet',
                url: '/news/launch',
                admin_url: '/admin/news/n1',
                visibility: 'public',
                is_published: true,
                score: 1.2,
                facets: {},
                sort_date: null,
              },
            ];
      return Promise.resolve(
        jsonResponse({
          query: parsed.searchParams.get('q') ?? '',
          total: hits.length,
          limit: 20,
          offset: 0,
          mode: 'hybrid',
          hits,
          facets: [
            { source_id: 'news', label: 'News', label_key: 'news.label', count: 7 },
            { source_id: 'pages', label: 'Pages', label_key: 'pages.label', count: 5 },
          ],
        }),
      );
    });
    vi.stubGlobal('fetch', fetchMock);
  });

  afterEach(() => {
    act(() => root?.unmount());
    host?.remove();
    vi.unstubAllGlobals();
  });

  async function mount(canManage = true) {
    host = document.createElement('div');
    document.body.append(host);
    root = createRoot(host);
    await act(async () => {
      root?.render(
        <AdminIndex
          initialQuery=""
          canManage={canManage}
          semanticEnabled={true}
          indexingPaused={false}
          sources={[
            { id: 'news', label: 'News', label_key: 'news.label' },
            { id: 'pages', label: 'Pages', label_key: 'pages.label' },
          ]}
        />,
      );
    });
    // Flush initial effect promises.
    await act(async () => {
      await Promise.resolve();
    });
  }

  it('renders search input, results, and switches source tabs', async () => {
    await mount(false);
    expect(host?.querySelector('[data-testid="admin-search-input"]')).not.toBeNull();
    expect(host?.querySelector('[data-testid="search-index-status-panel"]')).toBeNull();
    expect(host?.textContent).toContain('Launch Announcement');
    expect(host?.textContent).toContain('Hybrid');

    const pagesTab = Array.from(host?.querySelectorAll('[role="tab"]') ?? []).find((el) =>
      el.textContent?.includes('Pages'),
    ) as HTMLButtonElement | undefined;
    expect(pagesTab).toBeDefined();

    await act(async () => {
      pagesTab?.click();
      await Promise.resolve();
    });

    expect(host?.textContent).toContain('About Page');
    expect(
      fetchMock.mock.calls.some(([url]) => String(url).includes('/api/search/admin?source=pages')),
    ).toBe(true);
  });

  it('shows index status panel and triggers pause & reindex for canManage', async () => {
    await mount(true);
    const panel = host?.querySelector('[data-testid="search-index-status-panel"]');
    expect(panel).not.toBeNull();
    expect(panel?.textContent).toContain('12');

    const pauseBtn = host?.querySelector(
      '[data-testid="search-pause-toggle"]',
    ) as HTMLButtonElement | null;
    expect(pauseBtn).not.toBeNull();

    await act(async () => {
      pauseBtn?.click();
      await Promise.resolve();
    });

    const pauseCall = fetchMock.mock.calls.find(([url]) => String(url) === '/api/search/pause');
    expect(pauseCall).toBeDefined();
    expect((pauseCall?.[1]?.headers as Record<string, string> | undefined)?.['X-CSRF-Token']).toBe(
      'test-csrf-token',
    );

    const reindexBtn = host?.querySelector(
      '[data-testid="search-reindex-button"]',
    ) as HTMLButtonElement | null;
    expect(reindexBtn).not.toBeNull();

    await act(async () => {
      reindexBtn?.click();
      await Promise.resolve();
    });

    const reindexCall = fetchMock.mock.calls.find(([url]) => String(url) === '/api/search/reindex');
    expect(reindexCall).toBeDefined();
    expect(
      (reindexCall?.[1]?.headers as Record<string, string> | undefined)?.['X-CSRF-Token'],
    ).toBe('test-csrf-token');
  });
});
