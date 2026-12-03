// @vitest-environment happy-dom
import * as React from 'react';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const aiProps = { current: { ai: { chat: true, fast: true, vision: false, embedding: false } } };

vi.mock('@inertiajs/react', () => ({
  usePage: () => ({ props: aiProps.current }),
}));

import { NewsSeoAiAssist } from './NewsSeoAiAssist';
import { NewsSeoAiAssistSlot, registerNewsSeoAiAssist } from './seoAiSlot';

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

describe('news NewsSeoAiAssist', () => {
  let root: Root | undefined;
  let host: HTMLDivElement | undefined;

  beforeEach(() => {
    aiProps.current = { ai: { chat: true, fast: true, vision: false, embedding: false } };
  });

  afterEach(() => {
    act(() => root?.unmount());
    host?.remove();
    registerNewsSeoAiAssist(null);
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
    registerNewsSeoAiAssist(null);
    await mount(<NewsSeoAiAssistSlot articleId={4} field="excerpt" onApply={vi.fn()} />);
    expect(host?.textContent).toBe('');

    registerNewsSeoAiAssist(NewsSeoAiAssist);
    aiProps.current = { ai: { chat: false, fast: false, vision: false, embedding: false } };
    await act(async () => {
      root?.render(<NewsSeoAiAssistSlot articleId={4} field="excerpt" onApply={vi.fn()} />);
    });
    expect(document.body.querySelector('[data-testid="ai-suggest-excerpt"]')).toBeNull();
  });

  it('suggests excerpt, lets editor edit, normalizes newlines, and applies without auto-saving', async () => {
    registerNewsSeoAiAssist(NewsSeoAiAssist);
    const onApply = vi.fn();
    const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) =>
      jsonResponse({
        suggestion: 'Researchers published a new solar grid study.',
        field: 'excerpt',
        locale: 'en',
        model: 'fast-1',
      }),
    );
    vi.stubGlobal('fetch', fetchMock);

    await mount(<NewsSeoAiAssistSlot articleId={42} field="excerpt" onApply={onApply} />);

    await act(async () => {
      document.body.querySelector<HTMLButtonElement>('[data-testid="ai-suggest-excerpt"]')?.click();
    });

    const textarea = document.body.querySelector<HTMLTextAreaElement>('textarea');
    expect(textarea?.value).toBe('Researchers published a new solar grid study.');

    await act(async () => {
      if (textarea) setTextareaValue(textarea, 'Solar grid\nbreakthrough\tin Europe.');
    });

    await act(async () => {
      findButton('Accept')?.click();
    });

    expect(onApply).toHaveBeenCalledWith('Solar grid breakthrough in Europe.');
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0]?.[0]).toBe('/api/news/articles/42/suggest-seo');
  });

  it('clears stale suggestion on failed retry and shows 402/503 AiQuotaError', async () => {
    registerNewsSeoAiAssist(NewsSeoAiAssist);
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        jsonResponse({
          suggestion: 'Initial headline',
          field: 'seo_title',
          locale: 'en',
          model: 'fast-1',
        }),
      )
      .mockResolvedValueOnce(
        jsonResponse(
          {
            detail: 'quota_exceeded',
            meter: 'ai.requests',
            used: 5,
            limit: 5,
            resets_at: '2026-12-31T00:00:00Z',
          },
          402,
        ),
      )
      .mockResolvedValueOnce(jsonResponse({ detail: 'ai_not_configured' }, 503));
    vi.stubGlobal('fetch', fetchMock);

    await mount(
      <NewsSeoAiAssistSlot articleId={9} field="seo_title" title="Draft" onApply={vi.fn()} />,
    );

    await act(async () => {
      document.body
        .querySelector<HTMLButtonElement>('[data-testid="ai-suggest-seo_title"]')
        ?.click();
    });
    expect(document.body.querySelector<HTMLTextAreaElement>('textarea')?.value).toBe(
      'Initial headline',
    );

    await act(async () => {
      findButton('Regenerate')?.click();
    });
    expect(document.body.querySelector<HTMLTextAreaElement>('textarea')?.value).toBe('');
    const quotaAlert = document.body.querySelector('[data-ai-error-code="quota_exceeded"]');
    expect(quotaAlert).not.toBeNull();
    expect(quotaAlert?.textContent).toContain('5');

    await act(async () => {
      findButton('Regenerate')?.click();
    });
    expect(document.body.querySelector('[data-ai-error-code="ai_not_configured"]')).not.toBeNull();
  });

  it('aborts in-flight request on close, unmount, or articleId change', async () => {
    registerNewsSeoAiAssist(NewsSeoAiAssist);
    let capturedSignal: AbortSignal | undefined;
    const fetchMock = vi.fn((_url: string, init?: RequestInit) => {
      capturedSignal = init?.signal ?? undefined;
      return new Promise<Response>(() => {});
    });
    vi.stubGlobal('fetch', fetchMock);

    await mount(<NewsSeoAiAssistSlot articleId={1} field="excerpt" onApply={vi.fn()} />);

    await act(async () => {
      document.body.querySelector<HTMLButtonElement>('[data-testid="ai-suggest-excerpt"]')?.click();
    });
    expect(capturedSignal?.aborted).toBe(false);

    // Changing articleId aborts in-flight request.
    await act(async () => {
      root?.render(<NewsSeoAiAssistSlot articleId={2} field="excerpt" onApply={vi.fn()} />);
    });
    expect(capturedSignal?.aborted).toBe(true);

    // Unmount aborts in-flight request.
    await act(async () => {
      document.body.querySelector<HTMLButtonElement>('[data-testid="ai-suggest-excerpt"]')?.click();
    });
    expect(capturedSignal?.aborted).toBe(false);
    await act(async () => {
      root?.unmount();
    });
    expect(capturedSignal?.aborted).toBe(true);
  });
});
