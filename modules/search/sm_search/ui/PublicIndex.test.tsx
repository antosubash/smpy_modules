// @vitest-environment happy-dom
import * as React from 'react';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@inertiajs/react', () => ({
  Head: () => null,
}));

import PublicIndex from '../pages/PublicIndex';

(globalThis as unknown as { React: unknown }).React = React;
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function jsonResponse(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

describe('PublicIndex', () => {
  let root: Root | undefined;
  let host: HTMLDivElement | undefined;
  let fetchMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = new URL(String(input), 'http://localhost');
      const q = url.searchParams.get('q') ?? '';
      if (url.pathname === '/api/search/public/suggest') {
        return Promise.resolve(
          jsonResponse({
            query: q,
            suggestions: [
              {
                source_id: 'news',
                doc_id: 'n1',
                title: 'Climate Policy',
                url: '/news/climate-policy',
                locale: 'en',
              },
            ],
          }),
        );
      }
      if (q === 'nonexistent') {
        return Promise.resolve(
          jsonResponse({
            query: q,
            total: 0,
            limit: 20,
            offset: 0,
            mode: 'keyword',
            hits: [],
            facets: [{ source_id: 'news', label: 'News', label_key: 'news.label', count: 0 }],
          }),
        );
      }
      return Promise.resolve(
        jsonResponse({
          query: q,
          total: 1,
          limit: 20,
          offset: 0,
          mode: 'keyword',
          hits: [
            {
              source_id: 'news',
              doc_id: 'n1',
              locale: 'en',
              title: 'Climate Policy Brief',
              snippet: 'Summary of published climate brief',
              url: '/news/climate-policy',
              admin_url: '',
              visibility: 'public',
              is_published: true,
              score: 1.5,
              facets: {},
              sort_date: null,
            },
          ],
          facets: [{ source_id: 'news', label: 'News', label_key: 'news.label', count: 1 }],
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

  async function mount(initialQuery: string) {
    host = document.createElement('div');
    document.body.append(host);
    root = createRoot(host);
    await act(async () => {
      root?.render(
        <PublicIndex
          initialQuery={initialQuery}
          locale="en"
          sources={[{ id: 'news', label: 'News', label_key: 'news.label' }]}
        />,
      );
    });
    await act(async () => {
      await Promise.resolve();
    });
  }

  it('renders results and source pills for a matching query with zero admin controls', async () => {
    await mount('climate');
    expect(host?.querySelector('[data-testid="public-search-input"]')).not.toBeNull();
    expect(host?.querySelector('[data-testid="public-search-results"]')).not.toBeNull();
    expect(host?.querySelector('[data-testid="public-source-pills"]')?.textContent).toContain(
      'News (1)',
    );
    expect(host?.textContent).toContain('Climate Policy Brief');
    expect(host?.querySelector('[data-testid="search-index-status-panel"]')).toBeNull();
  });

  it('renders no-results state when zero hits match', async () => {
    await mount('nonexistent');
    const empty = host?.querySelector('[data-testid="public-search-no-results"]');
    expect(empty).not.toBeNull();
    expect(empty?.textContent).toContain('nonexistent');
  });

  it('renders and selects object autocomplete suggestions without crashing', async () => {
    vi.useFakeTimers();
    try {
      await mount('clim');
      const input = host?.querySelector<HTMLInputElement>('[data-testid="public-search-input"]');
      expect(input).not.toBeNull();
      await act(async () => {
        input?.focus();
        await vi.advanceTimersByTimeAsync(250);
      });
      const list = host?.querySelector('[data-testid="public-search-suggestions"]');
      expect(list).not.toBeNull();
      expect(list?.textContent).toContain('Climate Policy');
      const button = list?.querySelector('button');
      expect(button).not.toBeNull();
      await act(async () => {
        button?.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }));
        await Promise.resolve();
      });
      expect(input?.value).toBe('Climate Policy');
      expect(fetchMock).toHaveBeenCalledWith(
        expect.stringContaining('/api/search/public?q=Climate+Policy'),
        expect.anything(),
      );
    } finally {
      vi.useRealTimers();
    }
  });
});
