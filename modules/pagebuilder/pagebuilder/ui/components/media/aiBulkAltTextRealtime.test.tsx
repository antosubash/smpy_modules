// @vitest-environment happy-dom
/** Realtime progress + fallback polling tests for useBulkAltTextJob (#551). */
import type { RealtimeStatus } from '@simple-module-py/realtime';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { BULK_ALT_TEXT_CHANNEL } from '../../hooks/useBulkAltTextRealtime';

const mockUsePage = vi.fn();
const useRealtimeMock = vi.fn();
let realtimeStatus: RealtimeStatus = 'idle';
let latestOnEvent: ((event: { channel: string; key: string; event: string }) => void) | undefined;

vi.mock('@inertiajs/react', () => ({
  usePage: () => mockUsePage(),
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

const mockStartBulk = vi.fn();
const mockGetBulk = vi.fn();

vi.mock('../../utils/mediaApi', () => ({
  suggestMediaAltText: vi.fn(),
  startBulkSuggestAltText: (...args: unknown[]) => mockStartBulk(...args),
  getBulkSuggestAltText: (...args: unknown[]) => mockGetBulk(...args),
  updateAsset: vi.fn(),
}));

import { BulkAltTextSuggest } from './aiBulkAltTextDialog';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let root: Root | null = null;

function mount(element: React.ReactElement): void {
  const host = document.createElement('div');
  document.body.append(host);
  root = createRoot(host);
  act(() => {
    root?.render(element);
  });
}

describe('BulkAltTextSuggest realtime progress with polling fallback', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    mockUsePage.mockReset().mockReturnValue({ props: { ai: { vision: true } } });
    useRealtimeMock.mockReset();
    mockStartBulk.mockReset();
    mockGetBulk.mockReset();
    realtimeStatus = 'idle';
    latestOnEvent = undefined;
  });

  afterEach(() => {
    if (root) {
      act(() => root?.unmount());
      root = null;
    }
    document.body.innerHTML = '';
    vi.useRealTimers();
  });

  it('fetches on realtime events and skips timer polling while stream is open', async () => {
    realtimeStatus = 'open';
    mockStartBulk.mockResolvedValueOnce({
      job_id: 'job-rt-1',
      status: 'running',
      locale: 'en',
      total: 2,
      processed: 0,
      suggestions: [],
      error: null,
    });
    mockGetBulk
      .mockResolvedValueOnce({
        job_id: 'job-rt-1',
        status: 'running',
        locale: 'en',
        total: 2,
        processed: 1,
        suggestions: [],
        error: null,
      })
      .mockResolvedValueOnce({
        job_id: 'job-rt-1',
        status: 'succeeded',
        locale: 'en',
        total: 2,
        processed: 2,
        suggestions: [
          {
            asset_id: 1,
            original_filename: 'a.png',
            url: '/media/a.png',
            suggested_alt_text: 'A photo',
            model_name: 'vision-1',
            error: null,
          },
        ],
        error: null,
      });

    mount(
      <BulkAltTextSuggest locales={['en']} defaultLocale="en" folder={null} onApplied={vi.fn()} />,
    );

    const openBtn = document.querySelector<HTMLButtonElement>(
      '[data-testid="bulk-suggest-alt-button"]',
    );
    await act(async () => {
      openBtn?.click();
      await Promise.resolve();
    });
    const startBtn = Array.from(document.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('Generate suggestions'),
    );
    await act(async () => {
      startBtn?.click();
      await Promise.resolve();
    });

    expect(useRealtimeMock).toHaveBeenLastCalledWith(
      expect.objectContaining({
        channel: BULK_ALT_TEXT_CHANNEL,
        key: 'job-rt-1',
        only: [],
      }),
    );
    // Catch-up fetch ran once on open; no fast polls while open.
    expect(mockGetBulk).toHaveBeenCalledTimes(1);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10_000);
    });
    expect(mockGetBulk).toHaveBeenCalledTimes(1);

    // Server pushes completion event -> fetches immediately and finishes.
    await act(async () => {
      latestOnEvent?.({ channel: BULK_ALT_TEXT_CHANNEL, key: 'job-rt-1', event: 'completed' });
      await Promise.resolve();
    });
    expect(mockGetBulk).toHaveBeenCalledTimes(2);
    expect(document.body.textContent).toContain('a.png');
  });

  it('reconciles via slow safety-net timer if a realtime completion event is missed', async () => {
    realtimeStatus = 'open';
    mockStartBulk.mockResolvedValueOnce({
      job_id: 'job-rt-2',
      status: 'running',
      locale: 'en',
      total: 1,
      processed: 0,
      suggestions: [],
      error: null,
    });
    mockGetBulk
      .mockResolvedValueOnce({
        job_id: 'job-rt-2',
        status: 'running',
        locale: 'en',
        total: 1,
        processed: 0,
        suggestions: [],
        error: null,
      })
      .mockResolvedValueOnce({
        job_id: 'job-rt-2',
        status: 'succeeded',
        locale: 'en',
        total: 1,
        processed: 1,
        suggestions: [],
        error: null,
      });

    mount(
      <BulkAltTextSuggest locales={['en']} defaultLocale="en" folder={null} onApplied={vi.fn()} />,
    );
    await act(async () => {
      document.querySelector<HTMLButtonElement>('[data-testid="bulk-suggest-alt-button"]')?.click();
      await Promise.resolve();
    });
    const startBtn = Array.from(document.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('Generate suggestions'),
    );
    await act(async () => {
      startBtn?.click();
      await Promise.resolve();
    });
    expect(mockGetBulk).toHaveBeenCalledTimes(1);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(15_000);
    });
    expect(mockGetBulk).toHaveBeenCalledTimes(2);
  });

  it('falls back to interval polling when realtime is idle', async () => {
    realtimeStatus = 'idle';
    mockStartBulk.mockResolvedValueOnce({
      job_id: 'job-fb-1',
      status: 'running',
      locale: 'en',
      total: 1,
      processed: 0,
      suggestions: [],
      error: null,
    });
    mockGetBulk.mockResolvedValueOnce({
      job_id: 'job-fb-1',
      status: 'succeeded',
      locale: 'en',
      total: 1,
      processed: 1,
      suggestions: [],
      error: null,
    });

    mount(
      <BulkAltTextSuggest locales={['en']} defaultLocale="en" folder={null} onApplied={vi.fn()} />,
    );
    await act(async () => {
      document.querySelector<HTMLButtonElement>('[data-testid="bulk-suggest-alt-button"]')?.click();
      await Promise.resolve();
    });
    const startBtn = Array.from(document.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('Generate suggestions'),
    );
    await act(async () => {
      startBtn?.click();
      await Promise.resolve();
    });

    expect(mockGetBulk).toHaveBeenCalledTimes(0);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1500);
    });
    expect(mockGetBulk).toHaveBeenCalledTimes(1);
  });

  it('clears starting state when start returns an immediately succeeded job', async () => {
    realtimeStatus = 'open';
    mockStartBulk.mockResolvedValueOnce({
      job_id: 'job-imm-1',
      status: 'succeeded',
      locale: 'en',
      total: 0,
      processed: 0,
      suggestions: [],
      error: null,
    });
    mount(
      <BulkAltTextSuggest locales={['en']} defaultLocale="en" folder={null} onApplied={vi.fn()} />,
    );
    await act(async () => {
      document.querySelector<HTMLButtonElement>('[data-testid="bulk-suggest-alt-button"]')?.click();
      await Promise.resolve();
    });
    const startBtn = Array.from(document.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('Generate suggestions'),
    );
    await act(async () => {
      startBtn?.click();
      await Promise.resolve();
    });
    expect(mockGetBulk).not.toHaveBeenCalled();
    expect(document.querySelector('[role="progressbar"]')).toBeNull();
  });
});
