// @vitest-environment happy-dom
import * as React from 'react';
import { act, useState } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { PublicSearchBar } from './PublicSearchBar';

(globalThis as unknown as { React: unknown }).React = React;
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function suggestionRes(q: string, title: string, docId = `doc-${q}`): Response {
  return Response.json({
    query: q,
    suggestions: [{ source_id: 'news', doc_id: docId, title, url: `/news/${q}`, locale: 'en' }],
  });
}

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

function setInputValue(input: HTMLInputElement, next: string) {
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set;
  setter?.call(input, next);
  input.dispatchEvent(new Event('input', { bubbles: true }));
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
    const input = host.querySelector<HTMLInputElement>('[data-testid="public-search-input"]');
    const form = host.querySelector<HTMLFormElement>('form');
    if (!input || !form) throw new Error('PublicSearchBar did not render input/form');
    return { input, form };
  }

  const list = () => host?.querySelector('[data-testid="public-search-suggestions"]');

  it('cancels pending debounce on submit and never shows stale suggestions on refocus', async () => {
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const q = new URL(String(input), 'http://localhost').searchParams.get('q') ?? '';
      return Promise.resolve(suggestionRes(q, q === 'cat' ? 'Cats Guide' : 'Dogs Guide'));
    });
    vi.stubGlobal('fetch', fetchMock);
    const onSubmit = vi.fn();
    const { input, form } = await mount('cat', onSubmit);

    await act(async () => {
      input.focus();
      await vi.advanceTimersByTimeAsync(250);
    });
    expect(list()?.textContent).toContain('Cats Guide');
    expect(fetchMock).toHaveBeenCalledTimes(1);

    await act(async () => {
      setInputValue(input, 'dog');
    });
    await act(async () => {
      form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
      await vi.advanceTimersByTimeAsync(300);
    });
    expect(onSubmit).toHaveBeenCalledWith('dog');
    expect(fetchMock).toHaveBeenCalledTimes(1);

    await act(async () => {
      input.blur();
      input.focus();
    });
    expect(list()).toBeNull();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(250);
    });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(list()?.textContent).toContain('Dogs Guide');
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
    const { form } = await mount('climate', onSubmit);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(250);
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(capturedSignal?.aborted).toBe(false);

    await act(async () => {
      form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    });
    expect(onSubmit).toHaveBeenCalledWith('climate');
    expect(capturedSignal?.aborted).toBe(true);
  });

  it('restarts suggest when user types a trailing space after submitting', async () => {
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const q = new URL(String(input), 'http://localhost').searchParams.get('q') ?? '';
      return Promise.resolve(suggestionRes(q, 'Alpha Result', 'd1'));
    });
    vi.stubGlobal('fetch', fetchMock);
    const { input, form } = await mount('al', vi.fn());

    await act(async () => {
      input.focus();
      form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
      await vi.advanceTimersByTimeAsync(250);
    });
    expect(fetchMock).toHaveBeenCalledTimes(0);

    await act(async () => {
      setInputValue(input, 'al ');
      await vi.advanceTimersByTimeAsync(250);
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(list()?.textContent).toContain('Alpha Result');
  });

  it('does not schedule another suggest request after clicking a suggestion', async () => {
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const q = new URL(String(input), 'http://localhost').searchParams.get('q') ?? '';
      return Promise.resolve(suggestionRes(q, 'Climate Policy', 'c1'));
    });
    vi.stubGlobal('fetch', fetchMock);
    const onSubmit = vi.fn();
    const { input } = await mount('clim', onSubmit);

    await act(async () => {
      input.focus();
      await vi.advanceTimersByTimeAsync(250);
    });
    const btn = list()?.querySelector<HTMLButtonElement>('button');
    expect(btn).not.toBeNull();
    await act(async () => {
      btn?.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }));
      await vi.advanceTimersByTimeAsync(300);
    });
    expect(onSubmit).toHaveBeenCalledWith('Climate Policy');
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('ignores a late superseded response and keeps newer suggestions for the same key', async () => {
    let resolveFirst!: (res: Response) => void;
    let callCount = 0;
    const fetchMock = vi.fn(() => {
      callCount += 1;
      if (callCount === 1) {
        return new Promise<Response>((resolve) => {
          resolveFirst = resolve;
        });
      }
      return Promise.resolve(suggestionRes('cat', 'Newer Cat', 'new'));
    });
    vi.stubGlobal('fetch', fetchMock);
    const { input, form } = await mount('cat', vi.fn());

    await act(async () => {
      input.focus();
      await vi.advanceTimersByTimeAsync(250);
    });
    await act(async () => {
      form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
      input.blur();
      input.focus();
      await vi.advanceTimersByTimeAsync(250);
    });
    expect(list()?.textContent).toContain('Newer Cat');

    await act(async () => {
      resolveFirst(suggestionRes('cat', 'Stale Cat', 'old'));
      await Promise.resolve();
    });
    expect(list()?.textContent).toContain('Newer Cat');
  });

  it('keeps autocomplete working after exact-match click and clears below 2 chars', async () => {
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const q = new URL(String(input), 'http://localhost').searchParams.get('q') ?? '';
      return Promise.resolve(suggestionRes(q, 'Climate', 'e1'));
    });
    vi.stubGlobal('fetch', fetchMock);
    const onSubmit = vi.fn();
    const { input } = await mount('Climate', onSubmit);

    await act(async () => {
      input.focus();
      await vi.advanceTimersByTimeAsync(250);
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const btn = list()?.querySelector<HTMLButtonElement>('button');
    expect(btn).not.toBeNull();
    await act(async () => {
      btn?.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }));
    });
    expect(onSubmit).toHaveBeenCalledWith('Climate');
    await act(async () => {
      setInputValue(input, 'Climate ');
      await vi.advanceTimersByTimeAsync(250);
    });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(list()?.textContent).toContain('Climate');

    await act(async () => {
      setInputValue(input, 'C');
      await vi.advanceTimersByTimeAsync(250);
    });
    expect(list()).toBeNull();
    expect(fetchMock).toHaveBeenCalledTimes(2);
    await act(async () => {
      input.blur();
      input.focus();
      await vi.advanceTimersByTimeAsync(250);
    });
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});
