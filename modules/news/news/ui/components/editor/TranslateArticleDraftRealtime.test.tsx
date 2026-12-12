// @vitest-environment happy-dom
/** Realtime progress + polling fallback tests for TranslateArticleDraftControl (#551). */
import type { RealtimeStatus } from '@simple-module-py/realtime';
import * as React from 'react';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { NEWS_TRANSLATION_CHANNEL } from '../../hooks/useTranslationJobRealtime';

const useRealtimeMock = vi.fn();
let realtimeStatus: RealtimeStatus = 'idle';
let latestOnEvent: ((event: { channel: string; key: string; event: string }) => void) | undefined;

vi.mock('@inertiajs/react', () => ({
  usePage: () => ({ props: { ai: { chat: true } } }),
}));
vi.mock('@simple-module-py/realtime', () => ({
  useRealtime: (opts: {
    channel: string;
    key?: string;
    only: string[];
    onEvent?: (event: { channel: string; key: string; event: string }) => void;
  }) => {
    useRealtimeMock(opts);
    latestOnEvent = opts.onEvent;
    return { status: realtimeStatus };
  },
}));

import { TranslateArticleDraftControl } from './TranslateArticleDraftControl';

(globalThis as unknown as { React: unknown }).React = React;
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

describe('TranslateArticleDraftControl realtime progress with polling fallback', () => {
  let root: Root | undefined;
  let host: HTMLDivElement | undefined;

  beforeEach(() => {
    vi.useFakeTimers();
    useRealtimeMock.mockReset();
    realtimeStatus = 'idle';
    latestOnEvent = undefined;
  });

  afterEach(() => {
    act(() => root?.unmount());
    host?.remove();
    vi.restoreAllMocks();
    vi.useRealTimers();
  });

  async function mount(node: React.ReactElement) {
    host = document.createElement('div');
    document.body.append(host);
    root = createRoot(host);
    await act(async () => {
      root?.render(node);
    });
  }

  function makeJob(
    id: number,
    status: 'running' | 'completed',
    completedChunks: number,
    totalChunks: number,
  ) {
    return {
      id,
      article_id: 7,
      target_locale: 'de',
      status,
      total_chunks: totalChunks,
      completed_chunks: completedChunks,
    };
  }

  it('fetches on realtime events and skips timer polling while stream is open', async () => {
    realtimeStatus = 'open';
    const onTranslated = vi.fn();
    const fetchMock = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(jsonResponse(makeJob(42, 'running', 0, 2), 202))
      .mockResolvedValueOnce(jsonResponse(makeJob(42, 'running', 1, 2)))
      .mockResolvedValueOnce(jsonResponse(makeJob(42, 'completed', 2, 2)));

    await mount(
      <TranslateArticleDraftControl
        articleId={7}
        targetLocale="de"
        onTranslated={onTranslated}
        pollIntervalMs={1000}
      />,
    );

    const btn = host?.querySelector<HTMLButtonElement>(
      '[data-testid="article-translate-draft-button"]',
    );
    await act(async () => {
      btn?.click();
      await Promise.resolve();
    });

    expect(useRealtimeMock).toHaveBeenLastCalledWith(
      expect.objectContaining({
        channel: NEWS_TRANSLATION_CHANNEL,
        key: '42',
        only: [],
      }),
    );
    // Start POST + one catch-up GET on open; no fast polls while stream stays open.
    expect(fetchMock).toHaveBeenCalledTimes(2);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10_000);
    });
    expect(fetchMock).toHaveBeenCalledTimes(2);

    // Realtime completion event triggers immediate GET and calls onTranslated once.
    await act(async () => {
      latestOnEvent?.({ channel: NEWS_TRANSLATION_CHANNEL, key: '42', event: 'completed' });
      await Promise.resolve();
    });
    expect(fetchMock).toHaveBeenCalledTimes(3);
    expect(onTranslated).toHaveBeenCalledTimes(1);
  });

  it('reconciles via slow safety-net timer if a realtime completion event is missed', async () => {
    realtimeStatus = 'open';
    const onTranslated = vi.fn();
    const fetchMock = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(jsonResponse(makeJob(60, 'running', 0, 1), 202))
      .mockResolvedValueOnce(jsonResponse(makeJob(60, 'running', 0, 1)))
      .mockResolvedValueOnce(jsonResponse(makeJob(60, 'completed', 1, 1)));

    await mount(
      <TranslateArticleDraftControl
        articleId={7}
        targetLocale="de"
        onTranslated={onTranslated}
        pollIntervalMs={1000}
      />,
    );

    await act(async () => {
      host
        ?.querySelector<HTMLButtonElement>('[data-testid="article-translate-draft-button"]')
        ?.click();
      await Promise.resolve();
    });
    expect(fetchMock).toHaveBeenCalledTimes(2);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(15_000);
    });
    expect(fetchMock).toHaveBeenCalledTimes(3);
    expect(onTranslated).toHaveBeenCalledTimes(1);
  });

  it('falls back to interval polling when realtime is idle', async () => {
    realtimeStatus = 'idle';
    const onTranslated = vi.fn();
    const fetchMock = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(jsonResponse(makeJob(51, 'running', 0, 1), 202))
      .mockResolvedValueOnce(jsonResponse(makeJob(51, 'completed', 1, 1)));

    await mount(
      <TranslateArticleDraftControl
        articleId={7}
        targetLocale="de"
        onTranslated={onTranslated}
        pollIntervalMs={1000}
      />,
    );

    await act(async () => {
      host
        ?.querySelector<HTMLButtonElement>('[data-testid="article-translate-draft-button"]')
        ?.click();
      await Promise.resolve();
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1000);
    });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(onTranslated).toHaveBeenCalledTimes(1);
  });

  it('keeps polling on schedule when parent rerenders with a fresh onTranslated callback', async () => {
    realtimeStatus = 'idle';
    const onTranslated = vi.fn();
    const fetchMock = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(jsonResponse(makeJob(77, 'running', 0, 1), 202))
      .mockResolvedValueOnce(jsonResponse(makeJob(77, 'completed', 1, 1)));

    await mount(
      <TranslateArticleDraftControl
        articleId={7}
        targetLocale="de"
        onTranslated={() => onTranslated()}
        pollIntervalMs={1000}
      />,
    );
    await act(async () => {
      host
        ?.querySelector<HTMLButtonElement>('[data-testid="article-translate-draft-button"]')
        ?.click();
      await Promise.resolve();
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(500);
    });
    await mount(
      <TranslateArticleDraftControl
        articleId={7}
        targetLocale="de"
        onTranslated={() => onTranslated()}
        pollIntervalMs={1000}
      />,
    );
    await act(async () => {
      await vi.advanceTimersByTimeAsync(500);
    });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(onTranslated).toHaveBeenCalledTimes(1);
  });
});
