// @vitest-environment happy-dom
/**
 * Single-asset media AI alt-text controls (#391):
 * - Unregistered slots render nothing.
 * - Single "Suggest" button hides when `!useAiStatus().vision`, opens
 *   `AiSuggestionDialog`, lets the editor edit before accepting, and surfaces
 *   402/503 errors via `AiQuotaError`.
 */
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const mockUsePage = vi.fn();

vi.mock('@inertiajs/react', () => ({
  usePage: () => mockUsePage(),
}));

const mockSuggest = vi.fn();
const mockUpdateAsset = vi.fn();

vi.mock('../../utils/mediaApi', () => ({
  suggestMediaAltText: (...args: unknown[]) => mockSuggest(...args),
  startBulkSuggestAltText: vi.fn(),
  getBulkSuggestAltText: vi.fn(),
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

function setTextAreaValue(el: HTMLTextAreaElement, value: string): void {
  const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')?.set;
  setter?.call(el, value);
  el.dispatchEvent(new Event('input', { bubbles: true }));
}

beforeEach(() => {
  mockUsePage.mockReturnValue({
    props: { ai: { chat: true, fast: true, vision: true, embedding: false } },
  });
  mockSuggest.mockReset();
  mockUpdateAsset.mockReset();
  resetMediaAltTextControls();
});

afterEach(() => {
  act(() => root?.unmount());
  root = null;
  document.body.replaceChildren();
  resetMediaAltTextControls();
});

describe('Media AI single alt-text controls', () => {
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
      if (textarea) setTextAreaValue(textarea, 'Bergsee bei Sonnenaufgang');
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
});
