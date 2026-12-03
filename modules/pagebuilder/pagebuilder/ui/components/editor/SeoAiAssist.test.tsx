// @vitest-environment happy-dom
import * as React from 'react';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const aiProps = { current: { ai: { chat: true, fast: true, vision: false, embedding: false } } };

vi.mock('@inertiajs/react', () => ({
  usePage: () => ({ props: aiProps.current }),
}));

import { SeoAiAssist } from './SeoAiAssist';
import { registerSeoAiAssist, SeoAiAssistSlot } from './seoAiSlot';

(globalThis as unknown as { React: unknown }).React = React;
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  });
}

function setTextareaValue(textarea: HTMLTextAreaElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')?.set;
  setter?.call(textarea, value);
  textarea.dispatchEvent(new Event('input', { bubbles: true }));
}

function findButton(label: string): HTMLButtonElement | undefined {
  return Array.from(document.body.querySelectorAll<HTMLButtonElement>('button')).find(
    (btn) => btn.textContent?.trim() === label,
  );
}

describe('pagebuilder SeoAiAssist', () => {
  let root: Root | undefined;
  let host: HTMLDivElement | undefined;

  beforeEach(() => {
    aiProps.current = { ai: { chat: true, fast: true, vision: false, embedding: false } };
  });

  afterEach(() => {
    act(() => root?.unmount());
    host?.remove();
    registerSeoAiAssist(null);
    vi.unstubAllGlobals();
  });

  async function mount(node: React.ReactElement) {
    host = document.createElement('div');
    document.body.append(host);
    root = createRoot(host);
    await act(async () => {
      root?.render(node);
    });
  }

  it('renders nothing when unregistered or when fast slot is unavailable', async () => {
    registerSeoAiAssist(null);
    await mount(
      <SeoAiAssistSlot
        field="meta_title"
        pageId={1}
        title="Home"
        locale="en"
        draftData={{}}
        onApply={vi.fn()}
      />,
    );
    expect(host?.textContent).toBe('');

    registerSeoAiAssist(SeoAiAssist);
    aiProps.current = { ai: { chat: false, fast: false, vision: false, embedding: false } };
    await act(async () => {
      root?.render(
        <SeoAiAssistSlot
          field="meta_title"
          pageId={1}
          title="Home"
          locale="en"
          draftData={{}}
          onApply={vi.fn()}
        />,
      );
    });
    expect(document.body.querySelector('[data-testid="ai-suggest-meta_title"]')).toBeNull();
  });

  it('suggests, lets editor edit, normalizes newlines, and applies without auto-saving', async () => {
    registerSeoAiAssist(SeoAiAssist);
    const onApply = vi.fn();
    const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) =>
      jsonResponse({
        suggestion: 'Alpine Glaciers Report',
        field: 'meta_title',
        locale: 'en',
        model: 'fast-1',
      }),
    );
    vi.stubGlobal('fetch', fetchMock);

    await mount(
      <SeoAiAssistSlot
        field="meta_title"
        pageId={7}
        title="Climate"
        locale="en"
        draftData={{ content: [{ type: 'Text', props: { text: 'Glaciers' } }] }}
        onApply={onApply}
      />,
    );

    const trigger = document.body.querySelector<HTMLButtonElement>(
      '[data-testid="ai-suggest-meta_title"]',
    );
    expect(trigger).not.toBeNull();
    await act(async () => {
      trigger?.click();
    });

    const textarea = document.body.querySelector<HTMLTextAreaElement>('textarea');
    expect(textarea?.value).toBe('Alpine Glaciers Report');

    await act(async () => {
      if (textarea) setTextareaValue(textarea, 'Edited\nAlpine\r\nTitle  ');
    });

    const acceptBtn = findButton('Accept');
    await act(async () => {
      acceptBtn?.click();
    });

    expect(onApply).toHaveBeenCalledWith('Edited Alpine Title');
    // Only the suggest POST was made — never an auto-save PUT.
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0]?.[0]).toBe('/api/pagebuilder/pages/suggest-seo');
  });

  it('clears stale suggestion on failed regenerate and renders 402/503 AiQuotaError', async () => {
    registerSeoAiAssist(SeoAiAssist);
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        jsonResponse({
          suggestion: 'First draft',
          field: 'meta_description',
          locale: 'en',
          model: 'fast-1',
        }),
      )
      .mockResolvedValueOnce(
        jsonResponse(
          {
            detail: 'quota_exceeded',
            meter: 'ai.requests',
            used: 10,
            limit: 10,
            resets_at: '2026-12-31T00:00:00Z',
          },
          402,
        ),
      )
      .mockResolvedValueOnce(jsonResponse({ detail: 'ai_not_configured' }, 503));
    vi.stubGlobal('fetch', fetchMock);

    await mount(
      <SeoAiAssistSlot
        field="meta_description"
        pageId={7}
        title="Climate"
        locale="en"
        draftData={{ content: [{ type: 'Text', props: { text: 'Body' } }] }}
        onApply={vi.fn()}
      />,
    );

    const trigger = document.body.querySelector<HTMLButtonElement>(
      '[data-testid="ai-suggest-meta_description"]',
    );
    await act(async () => {
      trigger?.click();
    });
    expect(document.body.querySelector<HTMLTextAreaElement>('textarea')?.value).toBe('First draft');

    // Regenerate fails with 402 -> stale suggestion cleared + quota error shown.
    await act(async () => {
      findButton('Regenerate')?.click();
    });
    expect(document.body.querySelector<HTMLTextAreaElement>('textarea')?.value).toBe('');
    const quotaAlert = document.body.querySelector('[data-ai-error-code="quota_exceeded"]');
    expect(quotaAlert).not.toBeNull();
    expect(quotaAlert?.textContent).toContain('10');

    // Regenerate fails with 503 -> ai_not_configured error shown.
    await act(async () => {
      findButton('Regenerate')?.click();
    });
    expect(document.body.querySelector('[data-ai-error-code="ai_not_configured"]')).not.toBeNull();
  });

  it('aborts in-flight request when dialog closes or component unmounts', async () => {
    registerSeoAiAssist(SeoAiAssist);
    let capturedSignal: AbortSignal | undefined;
    const fetchMock = vi.fn((_url: string, init?: RequestInit) => {
      capturedSignal = init?.signal ?? undefined;
      return new Promise<Response>(() => {});
    });
    vi.stubGlobal('fetch', fetchMock);

    await mount(
      <SeoAiAssistSlot
        field="meta_title"
        pageId={7}
        title="Climate"
        locale="en"
        draftData={{ content: [{ type: 'Text', props: { text: 'Body' } }] }}
        onApply={vi.fn()}
      />,
    );

    await act(async () => {
      document.body
        .querySelector<HTMLButtonElement>('[data-testid="ai-suggest-meta_title"]')
        ?.click();
    });
    expect(capturedSignal?.aborted).toBe(false);

    await act(async () => {
      findButton('Discard')?.click();
    });
    expect(capturedSignal?.aborted).toBe(true);

    // Trigger again and unmount while in-flight.
    await act(async () => {
      document.body
        .querySelector<HTMLButtonElement>('[data-testid="ai-suggest-meta_title"]')
        ?.click();
    });
    expect(capturedSignal?.aborted).toBe(false);
    await act(async () => {
      root?.unmount();
    });
    expect(capturedSignal?.aborted).toBe(true);
  });
});
