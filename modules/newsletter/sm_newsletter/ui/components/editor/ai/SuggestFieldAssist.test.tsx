// @vitest-environment happy-dom
import { act, createElement } from 'react';
import { createRoot } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { HttpError } from '../../../utils/http';
import type { Block } from '../../../utils/types';
import { registerSuggestField, SuggestFieldSlot } from '../aiRegistry';
import { SuggestFieldAssist } from './SuggestFieldAssist';

const mockStatus = vi.hoisted(() => ({ chat: true, fast: true, vision: false, embedding: false }));
const mockSuggestSubject = vi.hoisted(() => vi.fn());

vi.mock('@inertiajs/react', () => ({
  usePage: () => ({ props: { ai: mockStatus } }),
}));

vi.mock('../../../utils/api', async (original) => ({
  ...(await original<typeof import('../../../utils/api')>()),
  api: { suggestSubject: mockSuggestSubject },
}));

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const BODY: Block[] = [
  { type: 'Heading', props: { id: 'h1', text: 'Autumn Update', level: '1', align: 'left' } },
];

describe('SuggestFieldAssist', () => {
  let root: ReturnType<typeof createRoot>;

  beforeEach(() => {
    mockStatus.fast = true;
    mockSuggestSubject.mockReset();
    registerSuggestField(undefined);
  });

  afterEach(() => {
    if (root) act(() => root.unmount());
    document.body.innerHTML = '';
    registerSuggestField(undefined);
  });

  async function mount(props: Partial<Parameters<typeof SuggestFieldSlot>[0]> = {}) {
    root = createRoot(document.body.appendChild(document.createElement('div')));
    await act(async () =>
      root.render(
        createElement(SuggestFieldSlot, {
          field: 'subject',
          body: BODY,
          subject: '',
          preheader: '',
          disabled: false,
          onApply: () => {},
          ...props,
        }),
      ),
    );
  }

  it('renders nothing when unregistered or when fast tier is unavailable', async () => {
    await mount();
    expect(document.querySelector('[data-testid="ai-suggest-subject"]')).toBeNull();

    registerSuggestField(SuggestFieldAssist);
    mockStatus.fast = false;
    act(() => root.unmount());
    document.body.innerHTML = '';
    await mount();
    expect(document.querySelector('[data-testid="ai-suggest-subject"]')).toBeNull();
  });

  it('disables trigger when campaign body has no text', async () => {
    registerSuggestField(SuggestFieldAssist);
    await mount({ body: [{ type: 'Spacer', props: { id: 's1', size: 'md' } }] });
    const btn = document.querySelector<HTMLButtonElement>('[data-testid="ai-suggest-subject"]');
    expect(btn).not.toBeNull();
    expect(btn?.disabled).toBe(true);
  });

  it('opens AiSuggestionDialog, lets editor edit and accept without auto-saving', async () => {
    registerSuggestField(SuggestFieldAssist);
    mockSuggestSubject.mockResolvedValue({
      subject: 'Autumn Highlights',
      preheader: 'See what is new.',
      model: 'fast-1',
    });
    const onApply = vi.fn();
    await mount({ onApply });

    const btn = document.querySelector<HTMLButtonElement>('[data-testid="ai-suggest-subject"]');
    expect(btn?.disabled).toBe(false);
    await act(async () => {
      btn?.click();
    });

    expect(mockSuggestSubject).toHaveBeenCalledTimes(1);
    expect(onApply).not.toHaveBeenCalled();

    const textarea = document.querySelector<HTMLTextAreaElement>('textarea');
    expect(textarea?.value).toBe('Autumn Highlights');

    await act(async () => {
      if (textarea) {
        const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')?.set;
        setter?.call(textarea, 'Edited Autumn Highlights');
        textarea.dispatchEvent(new Event('input', { bubbles: true }));
      }
    });

    const accept = [...document.querySelectorAll('button')].find(
      (b) => b.textContent?.trim() === 'Accept',
    );
    expect(accept).toBeDefined();
    await act(async () => {
      accept?.click();
    });

    expect(onApply).toHaveBeenCalledWith('Edited Autumn Highlights');
  });

  it('renders AiQuotaError when the server returns 402 quota_exceeded', async () => {
    registerSuggestField(SuggestFieldAssist);
    mockSuggestSubject.mockRejectedValue(
      new HttpError('quota_exceeded', 402, null, {
        detail: 'quota_exceeded',
        meter: 'ai.requests',
        used: 100,
        limit: 100,
        resets_at: null,
      }),
    );
    await mount();

    await act(async () => {
      document.querySelector<HTMLButtonElement>('[data-testid="ai-suggest-subject"]')?.click();
    });

    const alert = document.querySelector('[data-ai-error-code="quota_exceeded"]');
    expect(alert).not.toBeNull();
  });

  it('clears previous suggestion when a subsequent request fails', async () => {
    registerSuggestField(SuggestFieldAssist);
    mockSuggestSubject
      .mockResolvedValueOnce({
        subject: 'Stale Old Subject',
        preheader: 'Old preview',
        model: 'fast-1',
      })
      .mockRejectedValueOnce(new HttpError('ai_error', 502, null, { detail: 'ai_error' }));
    const onApply = vi.fn();
    await mount({ onApply });

    // First attempt succeeds, then user discards.
    await act(async () => {
      document.querySelector<HTMLButtonElement>('[data-testid="ai-suggest-subject"]')?.click();
    });
    expect(document.querySelector<HTMLTextAreaElement>('textarea')?.value).toBe(
      'Stale Old Subject',
    );
    const discard = [...document.querySelectorAll('button')].find(
      (b) => b.textContent?.trim() === 'Discard',
    );
    await act(async () => {
      discard?.click();
    });

    // Second attempt fails: old suggestion must NOT reappear or be acceptable.
    await act(async () => {
      document.querySelector<HTMLButtonElement>('[data-testid="ai-suggest-subject"]')?.click();
    });

    expect(document.querySelector('[data-ai-error-code="ai_error"]')).not.toBeNull();
    expect(document.querySelector<HTMLTextAreaElement>('textarea')?.value).toBe('');
    const accept = [...document.querySelectorAll('button')].find(
      (b) => b.textContent?.trim() === 'Accept',
    ) as HTMLButtonElement | undefined;
    expect(accept?.disabled).toBe(true);
    expect(onApply).not.toHaveBeenCalled();
  });
});
