// @vitest-environment happy-dom
import * as React from 'react';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  ArticleTranslateDraftSlot,
  registerArticleTranslateDraftControl,
  resetNewsAiSlots,
} from '../../utils/aiSlots';
import { SeoCard } from './SeoCard';
import { TranslateArticleDraftControl } from './TranslateArticleDraftControl';

(globalThis as unknown as { React: unknown }).React = React;
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let pageProps: { ai?: { chat?: boolean } } = {};

vi.mock('@inertiajs/react', () => ({
  usePage: () => ({ props: pageProps }),
}));

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

function SeoDirtyHarness({ onTranslated }: { onTranslated: () => void }) {
  const [seoDirty, setSeoDirty] = React.useState(false);
  return (
    <>
      <ArticleTranslateDraftSlot
        articleId={4}
        targetLocale="de"
        dirty={seoDirty}
        onTranslated={onTranslated}
        pollIntervalMs={50}
      />
      <SeoCard articleId={4} writeArticle={async () => true} onDirtyChange={setSeoDirty} />
    </>
  );
}

describe('TranslateArticleDraftControl dirty guard and expectedUpdatedAt', () => {
  let root: Root | undefined;
  let host: HTMLDivElement | undefined;

  afterEach(() => {
    act(() => root?.unmount());
    host?.remove();
    root = undefined;
    host = undefined;
    resetNewsAiSlots();
    pageProps = {};
    vi.restoreAllMocks();
    vi.useRealTimers();
  });

  async function mount(node: React.ReactElement) {
    if (!host) {
      host = document.createElement('div');
      document.body.append(host);
      root = createRoot(host);
    }
    await act(async () => {
      root?.render(node);
    });
  }

  it('disables starting while dirty and shows save-first notice', async () => {
    registerArticleTranslateDraftControl(TranslateArticleDraftControl);
    pageProps = { ai: { chat: true } };
    await mount(
      <ArticleTranslateDraftSlot articleId={4} targetLocale="de" dirty onTranslated={() => {}} />,
    );
    const btn = host?.querySelector<HTMLButtonElement>(
      '[data-testid="article-translate-draft-button"]',
    );
    expect(btn?.disabled).toBe(true);
    expect(host?.textContent).toContain('Save your changes');
  });

  it('sends expected_updated_at and prompts to reload instead of discarding dirty edits', async () => {
    vi.useFakeTimers();
    registerArticleTranslateDraftControl(TranslateArticleDraftControl);
    pageProps = { ai: { chat: true } };
    const onTranslated = vi.fn();

    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        jsonResponse(
          {
            id: 61,
            article_id: 4,
            target_locale: 'de',
            status: 'running',
            total_chunks: 1,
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
          id: 61,
          article_id: 4,
          target_locale: 'de',
          status: 'completed',
          total_chunks: 1,
          completed_chunks: 1,
          error_code: null,
          error_detail: null,
          model_name: 'chat-1',
        }),
      );
    vi.stubGlobal('fetch', fetchMock);

    await mount(
      <ArticleTranslateDraftSlot
        articleId={4}
        targetLocale="de"
        expectedUpdatedAt={null}
        dirty={false}
        onTranslated={onTranslated}
        pollIntervalMs={50}
      />,
    );

    await act(async () => {
      host
        ?.querySelector<HTMLButtonElement>('[data-testid="article-translate-draft-button"]')
        ?.click();
    });

    const sentBody = JSON.parse(String(fetchMock.mock.calls[0]?.[1]?.body ?? '{}'));
    expect(sentBody).toEqual({ expected_updated_at: null });

    await mount(
      <ArticleTranslateDraftSlot
        articleId={4}
        targetLocale="de"
        expectedUpdatedAt={null}
        dirty
        onTranslated={onTranslated}
        pollIntervalMs={50}
      />,
    );

    await act(async () => {
      await vi.advanceTimersByTimeAsync(50);
    });

    expect(onTranslated).not.toHaveBeenCalled();
    expect(host?.querySelector('[data-testid="article-translate-draft-ready"]')).not.toBeNull();

    await act(async () => {
      host
        ?.querySelector<HTMLButtonElement>('[data-testid="article-translate-draft-reload"]')
        ?.click();
    });
    expect(onTranslated).toHaveBeenCalledTimes(1);
  });

  it('keeps reload banner when SeoCard becomes dirty during a translation job', async () => {
    vi.useFakeTimers();
    registerArticleTranslateDraftControl(TranslateArticleDraftControl);
    pageProps = { ai: { chat: true } };
    const onTranslated = vi.fn();

    const fetchMock = vi.fn((url: string) => {
      if (url.includes('/translate-draft')) {
        return Promise.resolve(
          jsonResponse(
            {
              id: 77,
              article_id: 4,
              target_locale: 'de',
              status: 'running',
              total_chunks: 1,
              completed_chunks: 0,
              error_code: null,
              error_detail: null,
              model_name: null,
            },
            202,
          ),
        );
      }
      if (url.includes('/translation-jobs/77')) {
        return Promise.resolve(
          jsonResponse({
            id: 77,
            article_id: 4,
            target_locale: 'de',
            status: 'completed',
            total_chunks: 1,
            completed_chunks: 1,
            error_code: null,
            error_detail: null,
            model_name: 'chat-1',
          }),
        );
      }
      return Promise.resolve(
        jsonResponse({
          id: 4,
          meta_description: 'Initial summary',
          og_image: '',
          canonical_url: '',
          index_in_search: true,
        }),
      );
    });
    vi.stubGlobal('fetch', fetchMock);

    await mount(<SeoDirtyHarness onTranslated={onTranslated} />);

    await act(async () => {
      host
        ?.querySelector<HTMLButtonElement>('[data-testid="article-translate-draft-button"]')
        ?.click();
    });

    // Edit SeoCard summary while translation is running.
    const textarea = host?.querySelector<HTMLTextAreaElement>('#article-meta-description');
    expect(textarea).not.toBeNull();
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')?.set;
      setter?.call(textarea, 'Unsaved SEO summary edit');
      textarea?.dispatchEvent(new Event('input', { bubbles: true }));
    });

    await act(async () => {
      await vi.advanceTimersByTimeAsync(50);
    });

    expect(onTranslated).not.toHaveBeenCalled();
    expect(host?.querySelector('[data-testid="article-translate-draft-ready"]')).not.toBeNull();
  });
});
