// @vitest-environment happy-dom
import * as React from 'react';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@inertiajs/react', () => ({
  usePage: () => ({
    props: { ai: { chat: true, fast: true, vision: false, embedding: false } },
  }),
}));

import type { ArticleRead } from '../../utils/api';
import { type ArticleDraft, ArticleInspector } from './ArticleInspector';
import { NewsSeoAiAssist } from './NewsSeoAiAssist';
import { SeoCard } from './SeoCard';
import { registerNewsSeoAiAssist } from './seoAiSlot';

(globalThis as unknown as { React: unknown }).React = React;
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  });
}

function findButton(label: string): HTMLButtonElement | undefined {
  return Array.from(document.body.querySelectorAll<HTMLButtonElement>('button')).find(
    (btn) => btn.textContent?.trim() === label,
  );
}

const SAMPLE_ARTICLE: ArticleRead = {
  id: 17,
  slug: 'solar-grid',
  locale: 'en',
  translation_group: 'grp-1',
  title: 'Original Headline',
  status: 'draft',
  category: '',
  pinned: false,
  show_in_feed: true,
  author: '',
  published_at: null,
  updated_at: '2026-01-01T00:00:00Z',
  url: '/news/solar-grid',
  edit_url: '/admin/news/17/body',
  excerpt: '',
  cover_image_url: '',
  has_unpublished_changes: false,
  tags: [],
};

const SAMPLE_DRAFT: ArticleDraft = {
  title: 'Original Headline',
  slug: 'solar-grid',
  category: '',
  tags: [],
  date: '',
  time: '',
  author: '',
  pinned: false,
  showInFeed: true,
};

describe('ArticleInspector and SeoCard wire seo_title, meta_description, and excerpt', () => {
  let root: Root | undefined;
  let host: HTMLDivElement | undefined;

  beforeEach(() => {
    registerNewsSeoAiAssist(NewsSeoAiAssist);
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

  it('wires seo_title in ArticleInspector and updates draft without auto-saving', async () => {
    const onChange = vi.fn();
    const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) =>
      jsonResponse({
        suggestion: 'Solar Grid Milestone',
        field: 'seo_title',
        locale: 'en',
        model: 'fast-1',
      }),
    );
    vi.stubGlobal('fetch', fetchMock);

    await mount(
      <ArticleInspector
        article={SAMPLE_ARTICLE}
        draft={SAMPLE_DRAFT}
        categories={[]}
        tagSuggestions={[]}
        busy={false}
        onChange={onChange}
      />,
    );

    const trigger = document.body.querySelector<HTMLButtonElement>(
      '[data-testid="ai-suggest-seo_title"]',
    );
    expect(trigger).not.toBeNull();
    await act(async () => {
      trigger?.click();
    });
    await act(async () => {
      findButton('Accept')?.click();
    });

    expect(onChange).toHaveBeenCalledWith({ title: 'Solar Grid Milestone' });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const body = JSON.parse(String(fetchMock.mock.calls[0]?.[1]?.body ?? '{}'));
    expect(body.field).toBe('seo_title');
  });

  it('wires both meta_description and excerpt in SeoCard without auto-saving', async () => {
    const writeArticle = vi.fn(async () => true);
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      if (url.endsWith('/detail')) {
        return jsonResponse({
          ...SAMPLE_ARTICLE,
          draft_data: {},
          has_published: false,
          meta_description: 'Initial summary',
          og_image: '',
          canonical_url: '',
          index_in_search: true,
          json_ld: null,
          rejection_note: null,
          publish_at: null,
          unpublish_at: null,
        });
      }
      const parsed = JSON.parse(String(init?.body ?? '{}')) as { field: string };
      return jsonResponse({
        suggestion:
          parsed.field === 'meta_description'
            ? 'Concise SEO description.'
            : 'Concise card excerpt.',
        field: parsed.field,
        locale: 'en',
        model: 'fast-1',
      });
    });
    vi.stubGlobal('fetch', fetchMock);

    await mount(<SeoCard articleId={17} writeArticle={writeArticle} />);

    // 1. meta_description Suggest button
    const descBtn = document.body.querySelector<HTMLButtonElement>(
      '[data-testid="ai-suggest-meta_description"]',
    );
    expect(descBtn).not.toBeNull();
    await act(async () => {
      descBtn?.click();
    });
    await act(async () => {
      findButton('Accept')?.click();
    });
    const summaryInput = document.body.querySelector<HTMLTextAreaElement>(
      '#article-meta-description',
    );
    expect(summaryInput?.value).toBe('Concise SEO description.');

    // 2. excerpt Suggest button
    const excerptBtn = document.body.querySelector<HTMLButtonElement>(
      '[data-testid="ai-suggest-excerpt"]',
    );
    expect(excerptBtn).not.toBeNull();
    await act(async () => {
      excerptBtn?.click();
    });
    await act(async () => {
      findButton('Accept')?.click();
    });
    expect(summaryInput?.value).toBe('Concise card excerpt.');

    // Neither Suggest action auto-saved the article.
    expect(writeArticle).not.toHaveBeenCalled();
    const suggestCalls = fetchMock.mock.calls.filter(([url]) => url.endsWith('/suggest-seo'));
    expect(suggestCalls).toHaveLength(2);
    expect(JSON.parse(String(suggestCalls[0]?.[1]?.body)).field).toBe('meta_description');
    expect(JSON.parse(String(suggestCalls[1]?.[1]?.body)).field).toBe('excerpt');
  });
});
