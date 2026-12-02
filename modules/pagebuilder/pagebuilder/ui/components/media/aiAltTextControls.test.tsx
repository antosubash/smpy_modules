// @vitest-environment happy-dom
/**
 * Media AI alt-text controls (#391):
 * - Unregistered slots render nothing.
 * - Single "Suggest" button hides when `!useAiStatus().vision` or non-image,
 *   opens `AiSuggestionDialog`, lets the editor edit before accepting, and
 *   surfaces 402/503 errors via `AiQuotaError`.
 * - Bulk suggest dialog starts a job, reviews editable suggestions, and saves
 *   only checked items via `updateAsset`.
 */
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const mockUsePage = vi.fn();

vi.mock('@inertiajs/react', () => ({
  usePage: () => mockUsePage(),
}));

const mockSuggest = vi.fn();
const mockStartBulk = vi.fn();
const mockGetBulk = vi.fn();
const mockUpdateAsset = vi.fn();

vi.mock('../../utils/mediaApi', () => ({
  suggestMediaAltText: (...args: unknown[]) => mockSuggest(...args),
  startBulkSuggestAltText: (...args: unknown[]) => mockStartBulk(...args),
  getBulkSuggestAltText: (...args: unknown[]) => mockGetBulk(...args),
  updateAsset: (...args: unknown[]) => mockUpdateAsset(...args),
}));

import { HttpError } from '../../utils/request';
import { SingleAltTextSuggest } from './aiAltTextControls';
import {
  MediaAltTextSuggestSlot,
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

function setInputValue(el: HTMLInputElement | HTMLTextAreaElement, value: string): void {
  const proto =
    el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
  const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;
  setter?.call(el, value);
  el.dispatchEvent(new Event('input', { bubbles: true }));
}

beforeEach(() => {
  mockUsePage.mockReturnValue({
    props: { ai: { chat: true, fast: true, vision: true, embedding: false } },
  });
  mockSuggest.mockReset();
  mockStartBulk.mockReset();
  mockGetBulk.mockReset();
  mockUpdateAsset.mockReset();
  resetMediaAltTextControls();
});

afterEach(() => {
  act(() => root?.unmount());
  root = null;
  document.body.replaceChildren();
  resetMediaAltTextControls();
});

describe('Media AI alt-text controls', () => {
  it('renders nothing when unregistered', () => {
    mount(
      <>
        <MediaAltTextSuggestSlot
          assetId={1}
          contentType="image/png"
          locales={['en']}
          defaultLocale="en"
          onApply={vi.fn()}
        />
        <MediaBulkAltTextSlot
          locales={['en']}
          defaultLocale="en"
          folder={null}
          onApplied={vi.fn()}
        />
      </>,
    );
    expect(document.body.textContent).toBe('');
  });

  it('hides controls when vision slot is unavailable', () => {
    mockUsePage.mockReturnValue({
      props: { ai: { chat: false, fast: false, vision: false, embedding: false } },
    });
    registerMediaAltTextControls({ Single: SingleAltTextSuggest, Bulk: BulkAltTextSuggest });

    mount(
      <>
        <MediaAltTextSuggestSlot
          assetId={1}
          contentType="image/png"
          locales={['en']}
          defaultLocale="en"
          onApply={vi.fn()}
        />
        <MediaBulkAltTextSlot
          locales={['en']}
          defaultLocale="en"
          folder={null}
          onApplied={vi.fn()}
        />
      </>,
    );
    expect(document.querySelector('[data-testid="suggest-alt-button"]')).toBeNull();
    expect(document.querySelector('[data-testid="bulk-suggest-alt-button"]')).toBeNull();
  });

  it('suggests alt text, lets editor edit, and calls onApply without saving directly', async () => {
    registerMediaAltTextControls({ Single: SingleAltTextSuggest, Bulk: BulkAltTextSuggest });
    mockSuggest.mockResolvedValue({
      alt_text: 'Mountain lake at sunrise',
      locale: 'de',
      model_name: 'vision-test',
    });
    const onApply = vi.fn();

    mount(
      <MediaAltTextSuggestSlot
        assetId={7}
        contentType="image/jpeg"
        locales={['en', 'de']}
        defaultLocale="de"
        onApply={onApply}
      />,
    );

    const button = document.querySelector<HTMLButtonElement>('[data-testid="suggest-alt-button"]');
    expect(button).not.toBeNull();
    act(() => button?.click());
    await flush();

    expect(mockSuggest).toHaveBeenCalledWith(7, { locale: 'de' }, expect.any(AbortSignal));
    const textarea = document.querySelector<HTMLTextAreaElement>('textarea');
    expect(textarea?.value).toBe('Mountain lake at sunrise');

    act(() => {
      if (textarea) setInputValue(textarea, 'Bergsee bei Sonnenaufgang');
    });
    await flush();

    const acceptBtn = Array.from(document.querySelectorAll('button')).find(
      (b) => b.textContent?.trim() === 'Accept',
    );
    expect(acceptBtn).toBeDefined();
    act(() => acceptBtn?.click());
    await flush();

    expect(onApply).toHaveBeenCalledWith('Bergsee bei Sonnenaufgang');
    expect(mockUpdateAsset).not.toHaveBeenCalled();
  });

  it('renders AiQuotaError when single suggest returns 402 quota_exceeded', async () => {
    registerMediaAltTextControls({ Single: SingleAltTextSuggest, Bulk: BulkAltTextSuggest });
    mockSuggest.mockRejectedValue(
      new HttpError('quota_exceeded', 402, undefined, {
        detail: 'quota_exceeded',
        meter: 'ai.requests',
        used: 100,
        limit: 100,
      }),
    );

    mount(
      <MediaAltTextSuggestSlot
        assetId={7}
        contentType="image/png"
        locales={['en']}
        defaultLocale="en"
        onApply={vi.fn()}
      />,
    );

    const button = document.querySelector<HTMLButtonElement>('[data-testid="suggest-alt-button"]');
    act(() => button?.click());
    await flush();

    const alert = document.querySelector('[data-ai-error-code="quota_exceeded"]');
    expect(alert).not.toBeNull();
  });

  it('runs bulk suggest, lets editor edit and save only selected items', async () => {
    registerMediaAltTextControls({ Single: SingleAltTextSuggest, Bulk: BulkAltTextSuggest });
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

    expect(mockStartBulk).toHaveBeenCalledWith({ locale: 'en', folder: 'pets' });
    expect(mockUpdateAsset).not.toHaveBeenCalled();

    // Uncheck second item, edit first item, then save selected.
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
});
