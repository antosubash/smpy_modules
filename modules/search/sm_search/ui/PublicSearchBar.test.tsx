// @vitest-environment happy-dom
import * as React from 'react';
import { act, useState } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { PublicSearchBar } from './components/PublicSearchBar';

(globalThis as unknown as { React: unknown }).React = React;
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function ControlledBar({
  initialValue = '',
  onSubmit,
}: {
  initialValue?: string;
  onSubmit: (q: string) => void;
}) {
  const [value, setValue] = useState(initialValue);
  return <PublicSearchBar value={value} locale="en" onChange={setValue} onSubmit={onSubmit} />;
}

describe('PublicSearchBar', () => {
  let root: Root | undefined;
  let host: HTMLDivElement | undefined;

  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    act(() => root?.unmount());
    host?.remove();
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  async function mount(initialValue: string, onSubmit: (q: string) => void) {
    host = document.createElement('div');
    document.body.append(host);
    root = createRoot(host);
    await act(async () => {
      root?.render(<ControlledBar initialValue={initialValue} onSubmit={onSubmit} />);
    });
  }

  function setInputValue(input: HTMLInputElement, next: string) {
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set;
    setter?.call(input, next);
    input.dispatchEvent(new Event('input', { bubbles: true }));
  }

  it('cancels pending debounce on submit and never shows stale suggestions on refocus', async () => {
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = new URL(String(input), 'http://localhost');
      const q = url.searchParams.get('q') ?? '';
      return Promise.resolve(
        Response.json({
          query: q,
          suggestions: [
            {
              source_id: 'news',
              doc_id: `doc-${q}`,
              title: q === 'cat' ? 'Cats Guide' : 'Dogs Guide',
              url: `/news/${q}`,
              locale: 'en',
            },
          ],
        }),
      );
    });
    vi.stubGlobal('fetch', fetchMock);
    const onSubmit = vi.fn();

    await mount('cat', onSubmit);
    const input = host?.querySelector<HTMLInputElement>('[data-testid="public-search-input"]');
    const form = host?.querySelector<HTMLFormElement>('form');
    expect(input).not.toBeNull();
    expect(form).not.toBeNull();

    // Load suggestions for "cat".
    await act(async () => {
      input?.focus();
      await vi.advanceTimersByTimeAsync(250);
    });
    expect(host?.querySelector('[data-testid="public-search-suggestions"]')?.textContent).toContain(
      'Cats Guide',
    );
    expect(fetchMock).toHaveBeenCalledTimes(1);

    // Change to "dog" and submit BEFORE the 220ms debounce fires.
    await act(async () => {
      setInputValue(input as HTMLInputElement, 'dog');
    });
    await act(async () => {
      form?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    });
    expect(onSubmit).toHaveBeenCalledWith('dog');

    // Advancing past the debounce must not fire the cancelled suggest request.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(300);
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);

    // Refocusing must NOT show stale "Cats Guide", and should restart suggest for "dog".
    await act(async () => {
      input?.blur();
      input?.focus();
    });
    expect(host?.querySelector('[data-testid="public-search-suggestions"]')).toBeNull();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(250);
    });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(host?.querySelector('[data-testid="public-search-suggestions"]')?.textContent).toContain(
      'Dogs Guide',
    );
  });

  it('aborts an in-flight suggest request when submitted', async () => {
    let capturedSignal: AbortSignal | undefined;
    const fetchMock = vi.fn((_input: RequestInfo | URL, init?: RequestInit) => {
      capturedSignal = init?.signal ?? undefined;
      return new Promise<Response>((_resolve, reject) => {
        capturedSignal?.addEventListener('abort', () => {
          reject(new DOMException('Aborted', 'AbortError'));
        });
      });
    });
    vi.stubGlobal('fetch', fetchMock);
    const onSubmit = vi.fn();

    await mount('climate', onSubmit);
    const form = host?.querySelector<HTMLFormElement>('form');
    expect(form).not.toBeNull();

    // Let debounce fire so suggestPublic is in flight.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(250);
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(capturedSignal?.aborted).toBe(false);

    // Submitting must abort the in-flight suggest request.
    await act(async () => {
      form?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    });
    expect(onSubmit).toHaveBeenCalledWith('climate');
    expect(capturedSignal?.aborted).toBe(true);
  });

  it('restarts suggest when user types a trailing space after submitting', async () => {
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = new URL(String(input), 'http://localhost');
      const q = url.searchParams.get('q') ?? '';
      return Promise.resolve(
        Response.json({
          query: q,
          suggestions: [
            {
              source_id: 'news',
              doc_id: 'd1',
              title: 'Alpha Result',
              url: '/news/alpha',
              locale: 'en',
            },
          ],
        }),
      );
    });
    vi.stubGlobal('fetch', fetchMock);
    const onSubmit = vi.fn();

    await mount('al', onSubmit);
    const input = host?.querySelector<HTMLInputElement>('[data-testid="public-search-input"]');
    const form = host?.querySelector<HTMLFormElement>('form');
    expect(input).not.toBeNull();
    expect(form).not.toBeNull();

    // Submit before debounce fires.
    await act(async () => {
      input?.focus();
      form?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(250);
    });
    expect(fetchMock).toHaveBeenCalledTimes(0);

    // Keep focus and type a trailing space; trimmed value is still "al" (2-char boundary).
    await act(async () => {
      setInputValue(input as HTMLInputElement, 'al ');
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(250);
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(host?.querySelector('[data-testid="public-search-suggestions"]')?.textContent).toContain(
      'Alpha Result',
    );
  });

  it('does not schedule another suggest request after clicking a suggestion', async () => {
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = new URL(String(input), 'http://localhost');
      const q = url.searchParams.get('q') ?? '';
      return Promise.resolve(
        Response.json({
          query: q,
          suggestions: [
            {
              source_id: 'news',
              doc_id: 'c1',
              title: 'Climate Policy',
              url: '/news/climate-policy',
              locale: 'en',
            },
          ],
        }),
      );
    });
    vi.stubGlobal('fetch', fetchMock);
    const onSubmit = vi.fn();

    await mount('clim', onSubmit);
    const input = host?.querySelector<HTMLInputElement>('[data-testid="public-search-input"]');
    await act(async () => {
      input?.focus();
      await vi.advanceTimersByTimeAsync(250);
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);

    const btn = host?.querySelector<HTMLButtonElement>(
      '[data-testid="public-search-suggestions"] button',
    );
    expect(btn).not.toBeNull();
    await act(async () => {
      btn?.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }));
    });
    expect(onSubmit).toHaveBeenCalledWith('Climate Policy');

    await act(async () => {
      await vi.advanceTimersByTimeAsync(300);
    });
    // No second suggest call for "Climate Policy".
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});
