// @vitest-environment happy-dom
import * as React from 'react';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const pageState: { props: Record<string, unknown> } = {
  props: { search: { public_route_prefix: '/find/' } },
};

vi.mock('@inertiajs/react', () => ({
  usePage: () => pageState,
}));

import { SiteSearchRender } from './blocks/SiteSearchRender';

(globalThis as unknown as { React: unknown }).React = React;
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

describe('SiteSearchRender', () => {
  let root: Root | undefined;
  let host: HTMLDivElement | undefined;

  beforeEach(() => {
    pageState.props = { search: { public_route_prefix: '/find/' } };
  });

  afterEach(() => {
    act(() => root?.unmount());
    host?.remove();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('uses configured public_route_prefix for redirect and inline view-all links', async () => {
    const assignSpy = vi.fn();
    Object.defineProperty(window, 'location', {
      value: { ...window.location, assign: assignSpy },
      writable: true,
    });

    host = document.createElement('div');
    document.body.append(host);
    root = createRoot(host);

    await act(async () => {
      root?.render(
        <SiteSearchRender
          mode="redirect"
          placeholder="Find"
          maxResults={5}
          showSourceFilter={false}
        />,
      );
    });

    const input = host.querySelector<HTMLInputElement>('input[type="search"]');
    const form = host.querySelector('form');
    expect(input).not.toBeNull();
    expect(form).not.toBeNull();

    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set;
      setter?.call(input, 'solar');
      input?.dispatchEvent(new Event('input', { bubbles: true }));
    });
    await act(async () => {
      form?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    });
    expect(assignSpy).toHaveBeenCalledWith('/find?q=solar');

    // Inline mode "view all results" link also uses configured public_route_prefix.
    vi.useFakeTimers();
    try {
      vi.stubGlobal(
        'fetch',
        vi.fn(() =>
          Promise.resolve(
            new Response(
              JSON.stringify({
                query: 'solar',
                total: 12,
                limit: 1,
                offset: 0,
                mode: 'keyword',
                hits: [
                  {
                    source_id: 'articles',
                    doc_id: '1',
                    locale: 'en',
                    title: 'Solar One',
                    snippet: 'Snippet',
                    url: '/news/solar-one',
                    admin_url: '',
                    visibility: 'public',
                    is_published: true,
                    score: 1,
                    facets: {},
                    sort_date: null,
                  },
                ],
                facets: [],
              }),
              { status: 200, headers: { 'Content-Type': 'application/json' } },
            ),
          ),
        ),
      );
      await act(async () => {
        root?.render(
          <SiteSearchRender
            mode="inline"
            placeholder="Find"
            maxResults={1}
            showSourceFilter={false}
          />,
        );
      });
      await act(async () => {
        await vi.advanceTimersByTimeAsync(250);
      });
      const links = Array.from(host.querySelectorAll('a'));
      const viewAll = links.find((a) => a.getAttribute('href') === '/find?q=solar');
      expect(viewAll).not.toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });
});
