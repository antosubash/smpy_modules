// @vitest-environment happy-dom
/**
 * Bulk AI alt-text dialog tests (#391):
 * - Runs bulk suggest, lets editor edit and save only selected items.
 * - Aborts and invalidates deferred start responses across close, reopen, and unmount.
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

function setInputValue(el: HTMLInputElement, value: string): void {
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set;
  setter?.call(el, value);
  el.dispatchEvent(new Event('input', { bubbles: true }));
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
  act(() => root?.unmount());
  root = null;
  document.body.replaceChildren();
  resetMediaAltTextControls();
});

describe('BulkAltTextSuggest', () => {
  it('runs bulk suggest, lets editor edit and save only selected items', async () => {
    mockStartBulk.mockResolvedValue({
      job_id: 'job-1',
      status: 'succeeded',
      locale: 'en',
      total: 2,
      processed: 2,
      error: null,
      suggestions: [
        {
          asset_id: 10,
          original_filename: 'cat.jpg',
          url: '/media/default/cat.jpg',
          suggested_alt_text: 'Sleeping orange cat',
          model_name: 'vision-test',
          error: null,
        },
        {
          asset_id: 11,
          original_filename: 'dog.jpg',
          url: '/media/default/dog.jpg',
          suggested_alt_text: 'Happy brown dog',
          model_name: 'vision-test',
          error: null,
        },
      ],
    });
    mockUpdateAsset.mockResolvedValue({});
    const onApplied = vi.fn();

    mount(
      <MediaBulkAltTextSlot
        locales={['en']}
        defaultLocale="en"
        folder="pets"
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

    expect(mockStartBulk).toHaveBeenCalledWith(
      { locale: 'en', folder: 'pets' },
      expect.any(AbortSignal),
    );
    expect(mockUpdateAsset).not.toHaveBeenCalled();

    const row11 = document.querySelector('[data-testid="bulk-alt-row-11"]');
    const checkbox11 = row11?.querySelector<HTMLInputElement>('input[type="checkbox"]');
    act(() => checkbox11?.click());
    await flush();

    const row10 = document.querySelector('[data-testid="bulk-alt-row-10"]');
    const input10 = row10?.querySelector<HTMLInputElement>('input[type="text"], input:not([type])');
    act(() => {
      if (input10) setInputValue(input10, 'Orange tabby cat sleeping');
    });
    await flush();

    const applyBtn = document.querySelector<HTMLButtonElement>(
      '[data-testid="bulk-apply-selected"]',
    );
    act(() => applyBtn?.click());
    await flush();

    expect(mockUpdateAsset).toHaveBeenCalledTimes(1);
    expect(mockUpdateAsset).toHaveBeenCalledWith(10, { alt_text: 'Orange tabby cat sleeping' });
    expect(onApplied).toHaveBeenCalledTimes(1);
  });

  it('aborts and ignores a deferred bulk start response after closing and reopening', async () => {
    let resolveDeferred!: (value: unknown) => void;
    let capturedSignal: AbortSignal | undefined;

    mockStartBulk.mockImplementation((_body: unknown, signal?: AbortSignal) => {
      capturedSignal = signal;
      return new Promise((resolve) => {
        resolveDeferred = resolve;
      });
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
    await flush();

    const startBtn = Array.from(document.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('Generate suggestions'),
    );
    act(() => startBtn?.click());
    await flush();

    expect(capturedSignal?.aborted).toBe(false);

    const cancelBtn = Array.from(document.querySelectorAll('button')).find(
      (b) => b.textContent?.trim() === 'Cancel',
    );
    act(() => cancelBtn?.click());
    await flush();

    expect(capturedSignal?.aborted).toBe(true);

    act(() => openBtn?.click());
    await flush();

    act(() => {
      resolveDeferred({
        job_id: 'stale-job',
        status: 'queued',
        locale: 'en',
        total: 3,
        processed: 0,
        suggestions: [],
        error: null,
      });
    });
    await flush();

    expect(mockGetBulk).not.toHaveBeenCalled();
    expect(document.querySelector('[data-testid="bulk-apply-selected"]')).toBeNull();
  });

  it('aborts and ignores a deferred bulk start response on unmount', async () => {
    let resolveDeferred!: (value: unknown) => void;
    let capturedSignal: AbortSignal | undefined;

    mockStartBulk.mockImplementation((_body: unknown, signal?: AbortSignal) => {
      capturedSignal = signal;
      return new Promise((resolve) => {
        resolveDeferred = resolve;
      });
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
    await flush();

    const startBtn = Array.from(document.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('Generate suggestions'),
    );
    act(() => startBtn?.click());
    await flush();

    expect(capturedSignal?.aborted).toBe(false);

    act(() => root?.unmount());
    root = null;
    expect(capturedSignal?.aborted).toBe(true);

    act(() => {
      resolveDeferred({
        job_id: 'unmounted-job',
        status: 'queued',
        locale: 'en',
        total: 1,
        processed: 0,
        suggestions: [],
        error: null,
      });
    });
    await flush();

    expect(mockGetBulk).not.toHaveBeenCalled();
  });
});
