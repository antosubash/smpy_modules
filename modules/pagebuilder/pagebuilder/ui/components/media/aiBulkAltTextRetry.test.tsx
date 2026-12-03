// @vitest-environment happy-dom
/**
 * Bulk AI alt-text dialog resilience tests (#391):
 * - Transient polling error exposes a Retry button that resumes polling.
 * - A stale save completing after close + reopen does not close the reopened dialog.
 */
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const mockUsePage = vi.fn();

vi.mock('@inertiajs/react', () => ({
  usePage: () => mockUsePage(),
}));

const mockStartBulk = vi.fn();
const mockGetBulk = vi.fn();
const mockUpdateAsset = vi.fn();

vi.mock('../../utils/mediaApi', () => ({
  suggestMediaAltText: vi.fn(),
  startBulkSuggestAltText: (...args: unknown[]) => mockStartBulk(...args),
  getBulkSuggestAltText: (...args: unknown[]) => mockGetBulk(...args),
  updateAsset: (...args: unknown[]) => mockUpdateAsset(...args),
}));

import { SingleAltTextSuggest } from './aiAltTextControls';
import {
  MediaBulkAltTextSlot,
  registerMediaAltTextControls,
  resetMediaAltTextControls,
} from './aiAltTextRegistry';
import { BulkAltTextSuggest } from './aiBulkAltTextDialog';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let root: Root | null = null;

async function flush(): Promise<void> {
  for (let i = 0; i < 6; i += 1) {
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
  }
}

function mount(element: React.ReactElement): void {
  const host = document.createElement('div');
  document.body.append(host);
  root = createRoot(host);
  act(() => {
    root?.render(element);
  });
}

beforeEach(() => {
  mockUsePage.mockReturnValue({
    props: { ai: { chat: true, fast: true, vision: true, embedding: false } },
  });
  mockStartBulk.mockReset();
  mockGetBulk.mockReset();
  mockUpdateAsset.mockReset();
  registerMediaAltTextControls({ Single: SingleAltTextSuggest, Bulk: BulkAltTextSuggest });
});

afterEach(() => {
  vi.useRealTimers();
  act(() => root?.unmount());
  root = null;
  document.body.replaceChildren();
  resetMediaAltTextControls();
});

describe('BulkAltTextSuggest resilience', () => {
  it('recovers from a transient polling error when the user clicks Retry', async () => {
    vi.useFakeTimers();
    mockStartBulk.mockResolvedValue({
      job_id: 'poll-job-1',
      status: 'queued',
      locale: 'en',
      total: 1,
      processed: 0,
      suggestions: [],
      error: null,
    });
    mockGetBulk.mockRejectedValueOnce(new Error('network blip')).mockResolvedValueOnce({
      job_id: 'poll-job-1',
      status: 'succeeded',
      locale: 'en',
      total: 1,
      processed: 1,
      error: null,
      suggestions: [
        {
          asset_id: 20,
          original_filename: 'bird.jpg',
          url: '/media/default/bird.jpg',
          suggested_alt_text: 'Blue jay on a branch',
          model_name: 'vision-test',
          error: null,
        },
      ],
    });

    mount(
      <MediaBulkAltTextSlot
        locales={['en']}
        defaultLocale="en"
        folder={null}
        onApplied={vi.fn()}
      />,
    );

    const openBtn = document.querySelector<HTMLButtonElement>(
      '[data-testid="bulk-suggest-alt-button"]',
    );
    act(() => openBtn?.click());
    await act(async () => {
      await Promise.resolve();
    });

    const startBtn = Array.from(document.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('Generate suggestions'),
    );
    act(() => startBtn?.click());
    await act(async () => {
      await Promise.resolve();
    });

    // Advance timer to trigger first poll (which fails transiently).
    await act(async () => {
      vi.advanceTimersByTime(1600);
      await Promise.resolve();
    });
    await act(async () => {
      await Promise.resolve();
    });

    const retryBtn = document.querySelector<HTMLButtonElement>('[data-testid="bulk-retry-poll"]');
    expect(retryBtn).not.toBeNull();

    // Click Retry -> second poll succeeds and renders the suggestion row.
    act(() => retryBtn?.click());
    await act(async () => {
      await Promise.resolve();
    });
    await act(async () => {
      await Promise.resolve();
    });

    expect(mockGetBulk).toHaveBeenCalledTimes(2);
    expect(document.querySelector('[data-testid="bulk-alt-row-20"]')).not.toBeNull();
  });

  it('ignores a stale save completion after closing and reopening the dialog', async () => {
    let resolveSave!: (value: unknown) => void;
    mockStartBulk.mockResolvedValue({
      job_id: 'save-job-1',
      status: 'succeeded',
      locale: 'en',
      total: 1,
      processed: 1,
      error: null,
      suggestions: [
        {
          asset_id: 30,
          original_filename: 'tree.jpg',
          url: '/media/default/tree.jpg',
          suggested_alt_text: 'Tall pine tree',
          model_name: 'vision-test',
          error: null,
        },
      ],
    });
    mockUpdateAsset.mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveSave = resolve;
        }),
    );
    const onApplied = vi.fn();

    mount(
      <MediaBulkAltTextSlot
        locales={['en']}
        defaultLocale="en"
        folder={null}
        onApplied={onApplied}
      />,
    );

    const openBtn = document.querySelector<HTMLButtonElement>(
      '[data-testid="bulk-suggest-alt-button"]',
    );
    act(() => openBtn?.click());
    await flush();

    const startBtn = Array.from(document.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('Generate suggestions'),
    );
    act(() => startBtn?.click());
    await flush();

    const applyBtn = document.querySelector<HTMLButtonElement>(
      '[data-testid="bulk-apply-selected"]',
    );
    act(() => applyBtn?.click());
    await flush();

    // Close dialog (Escape triggers Dialog onOpenChange(false)) while save is in flight.
    act(() => {
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    });
    await flush();

    // Reopen dialog for a fresh session.
    act(() => openBtn?.click());
    await flush();

    // Resolve the stale save promise from the previous session.
    act(() => resolveSave({}));
    await flush();

    // Reopened dialog must remain open with its fresh "Generate suggestions" button intact.
    const freshStartBtn = Array.from(document.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('Generate suggestions'),
    );
    expect(freshStartBtn).toBeDefined();
    expect(onApplied).not.toHaveBeenCalled();
  });
});
