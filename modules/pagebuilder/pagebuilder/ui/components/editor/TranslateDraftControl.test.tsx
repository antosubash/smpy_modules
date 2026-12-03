// @vitest-environment happy-dom
import * as React from 'react';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  registerTranslateDraftControl,
  resetAiSlots,
  TranslateDraftSlot,
} from '../../utils/aiSlots';
import { TranslateDraftControl } from './TranslateDraftControl';

(globalThis as unknown as { React: unknown }).React = React;
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let pageProps: { ai?: { chat?: boolean; fast?: boolean; vision?: boolean; embedding?: boolean } } =
  {};

vi.mock('@inertiajs/react', () => ({
  usePage: () => ({ props: pageProps }),
}));

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

describe('TranslateDraftSlot and TranslateDraftControl', () => {
  let root: Root | undefined;
  let host: HTMLDivElement | undefined;

  afterEach(() => {
    act(() => root?.unmount());
    host?.remove();
    resetAiSlots();
    pageProps = {};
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

  it('renders nothing when unregistered', async () => {
    pageProps = { ai: { chat: true } };
    await mount(<TranslateDraftSlot pageId={7} targetLocale="de" onTranslated={() => {}} />);
    expect(host?.innerHTML).toBe('');
  });

  it('renders nothing when chat slot is unavailable', async () => {
    registerTranslateDraftControl(TranslateDraftControl);
    pageProps = { ai: { chat: false } };
    await mount(<TranslateDraftSlot pageId={7} targetLocale="de" onTranslated={() => {}} />);
    expect(host?.innerHTML).toBe('');
  });

  it('triggers translation, polls progress, and calls onTranslated on completion', async () => {
    vi.useFakeTimers();
    registerTranslateDraftControl(TranslateDraftControl);
    pageProps = { ai: { chat: true } };
    const onTranslated = vi.fn();

    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        jsonResponse(
          {
            id: 11,
            page_id: 7,
            target_locale: 'de',
            status: 'running',
            total_chunks: 2,
            completed_chunks: 0,
            error_code: null,
            error_detail: null,
            model_name: null,
          },
          202,
        ),
      )
      .mockResolvedValueOnce(
        jsonResponse({
          id: 11,
          page_id: 7,
          target_locale: 'de',
          status: 'running',
          total_chunks: 2,
          completed_chunks: 1,
          error_code: null,
          error_detail: null,
          model_name: 'chat-1',
        }),
      )
      .mockResolvedValueOnce(
        jsonResponse({
          id: 11,
          page_id: 7,
          target_locale: 'de',
          status: 'completed',
          total_chunks: 2,
          completed_chunks: 2,
          error_code: null,
          error_detail: null,
          model_name: 'chat-1',
        }),
      );
    vi.stubGlobal('fetch', fetchMock);

    await mount(
      <TranslateDraftSlot
        pageId={7}
        targetLocale="de"
        onTranslated={onTranslated}
        pollIntervalMs={50}
      />,
    );

    const btn = host?.querySelector<HTMLButtonElement>('[data-testid="translate-draft-button"]');
    expect(btn).not.toBeNull();
    await act(async () => {
      btn?.click();
    });
    expect(host?.querySelector('[data-testid="translate-draft-progress"]')?.textContent).toContain(
      '0/2',
    );

    await act(async () => {
      await vi.advanceTimersByTimeAsync(50);
    });
    expect(host?.querySelector('[data-testid="translate-draft-progress"]')?.textContent).toContain(
      '1/2',
    );

    await act(async () => {
      await vi.advanceTimersByTimeAsync(50);
    });
    expect(onTranslated).toHaveBeenCalledTimes(1);
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });

  it('offers Retry on transient poll error and resumes the same job', async () => {
    vi.useFakeTimers();
    registerTranslateDraftControl(TranslateDraftControl);
    pageProps = { ai: { chat: true } };
    const onTranslated = vi.fn();

    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        jsonResponse(
          {
            id: 22,
            page_id: 7,
            target_locale: 'de',
            status: 'running',
            total_chunks: 2,
            completed_chunks: 0,
            error_code: null,
            error_detail: null,
            model_name: null,
          },
          202,
        ),
      )
      .mockRejectedValueOnce(new TypeError('network down'))
      .mockResolvedValueOnce(
        jsonResponse({
          id: 22,
          page_id: 7,
          target_locale: 'de',
          status: 'completed',
          total_chunks: 2,
          completed_chunks: 2,
          error_code: null,
          error_detail: null,
          model_name: 'chat-1',
        }),
      );
    vi.stubGlobal('fetch', fetchMock);

    await mount(
      <TranslateDraftSlot
        pageId={7}
        targetLocale="de"
        onTranslated={onTranslated}
        pollIntervalMs={50}
      />,
    );

    await act(async () => {
      host?.querySelector<HTMLButtonElement>('[data-testid="translate-draft-button"]')?.click();
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(50);
    });

    const retry = host?.querySelector<HTMLButtonElement>('[data-testid="translate-draft-retry"]');
    expect(retry).not.toBeNull();

    await act(async () => {
      retry?.click();
    });
    expect(onTranslated).toHaveBeenCalledTimes(1);
    // Still only 1 POST start + 2 GET polls (no duplicate start).
    expect(fetchMock).toHaveBeenCalledTimes(3);
    expect(String(fetchMock.mock.calls[2]?.[0])).toContain('/translation-jobs/22');
  });

  it('aborts and invalidates in-flight request on unmount', async () => {
    registerTranslateDraftControl(TranslateDraftControl);
    pageProps = { ai: { chat: true } };
    const onTranslated = vi.fn();
    let capturedSignal: AbortSignal | undefined;
    let resolveFetch: ((res: Response) => void) | undefined;

    const fetchMock = vi.fn((_url: string, init?: RequestInit) => {
      capturedSignal = init?.signal ?? undefined;
      return new Promise<Response>((resolve) => {
        resolveFetch = resolve;
      });
    });
    vi.stubGlobal('fetch', fetchMock);

    await mount(<TranslateDraftSlot pageId={7} targetLocale="de" onTranslated={onTranslated} />);
    await act(async () => {
      host?.querySelector<HTMLButtonElement>('[data-testid="translate-draft-button"]')?.click();
    });

    expect(capturedSignal?.aborted).toBe(false);
    act(() => root?.unmount());
    expect(capturedSignal?.aborted).toBe(true);

    // Late resolution after unmount must not invoke onTranslated.
    await act(async () => {
      resolveFetch?.(
        jsonResponse({
          id: 99,
          page_id: 7,
          target_locale: 'de',
          status: 'completed',
          total_chunks: 1,
          completed_chunks: 1,
          error_code: null,
          error_detail: null,
          model_name: null,
        }),
      );
    });
    expect(onTranslated).not.toHaveBeenCalled();
  });

  it.each([
    [
      402,
      { detail: 'quota_exceeded', meter: 'ai.requests', used: 10, limit: 10 },
      'quota_exceeded',
    ],
    [503, { detail: 'ai_not_configured' }, 'ai_not_configured'],
  ])('renders AiQuotaError on HTTP %i', async (status, body, expectedCode) => {
    registerTranslateDraftControl(TranslateDraftControl);
    pageProps = { ai: { chat: true } };
    vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(jsonResponse(body, status)));

    await mount(<TranslateDraftSlot pageId={7} targetLocale="de" onTranslated={() => {}} />);
    await act(async () => {
      host?.querySelector<HTMLButtonElement>('[data-testid="translate-draft-button"]')?.click();
    });

    const alert = host?.querySelector('[data-testid="translate-draft-error"]');
    expect(alert).not.toBeNull();
    expect(alert?.getAttribute('data-ai-error-code')).toBe(expectedCode);
  });
});
