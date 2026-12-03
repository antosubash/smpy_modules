// @vitest-environment happy-dom
import { act, createElement } from 'react';
import { createRoot } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import en from '../../../../locales/en.json';
import { HttpError } from '../../../utils/http';
import type { ArticleCardHit, ArticleDraft, Block } from '../../../utils/types';
import { DraftFromArticlesSlot, registerDraftFromArticles } from '../aiRegistry';
import { DraftFromArticlesAssist } from './DraftFromArticlesDialog';

const mockStatus = vi.hoisted(() => ({ chat: true, fast: true, vision: false, embedding: false }));
const mockSearchCards = vi.hoisted(() => vi.fn());
const mockDraftFromArticles = vi.hoisted(() => vi.fn());

vi.mock('@inertiajs/react', () => ({
  usePage: () => ({ props: { ai: mockStatus } }),
}));

vi.mock('../../../utils/api', async (original) => ({
  ...(await original<typeof import('../../../utils/api')>()),
  api: {
    searchCards: mockSearchCards,
    draftFromArticles: mockDraftFromArticles,
  },
}));

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const ARTICLE_HITS: ArticleCardHit[] = [
  {
    kind: 'article',
    source_id: 11,
    title: 'Solar Breakthrough',
    excerpt: 'Efficiency jumps 15%.',
    image_url: '',
    url: '/news/solar',
    locale: 'en',
  },
  {
    kind: 'article',
    source_id: 12,
    title: 'Ocean Currents',
    excerpt: 'New buoy measurements.',
    image_url: '',
    url: '/news/ocean',
    locale: 'en',
  },
];

const DRAFT_RESPONSE: ArticleDraft = {
  subject: 'Science Monthly',
  preheader: 'Solar and ocean updates.',
  intro: 'Welcome to this month in science.',
  blocks: [
    { type: 'Heading', props: { id: 'h1', text: 'Science Monthly', level: '1', align: 'left' } },
    { type: 'RichText', props: { id: 'r1', html: '<p>Welcome to this month in science.</p>' } },
    {
      type: 'ArticleCard',
      props: {
        id: 'c1',
        source_id: 11,
        title: 'Solar Breakthrough',
        excerpt: 'Efficiency jumps 15%.',
        image_url: '',
        url: '/news/solar',
        locale: 'en',
        snapshot_at: '2026-11-01T00:00:00+00:00',
      },
    },
  ],
  model: 'fast-1',
};

describe('DraftFromArticlesAssist', () => {
  let root: ReturnType<typeof createRoot>;

  beforeEach(() => {
    vi.useFakeTimers();
    mockStatus.fast = true;
    mockSearchCards.mockReset().mockResolvedValue(ARTICLE_HITS);
    mockDraftFromArticles.mockReset().mockResolvedValue(DRAFT_RESPONSE);
    registerDraftFromArticles(DraftFromArticlesAssist);
  });

  afterEach(() => {
    vi.useRealTimers();
    if (root) act(() => root.unmount());
    document.body.innerHTML = '';
    registerDraftFromArticles(undefined);
  });

  async function mount(props: Partial<Parameters<typeof DraftFromArticlesSlot>[0]> = {}) {
    root = createRoot(document.body.appendChild(document.createElement('div')));
    await act(async () =>
      root.render(
        createElement(DraftFromArticlesSlot, {
          newsAvailable: true,
          disabled: false,
          existingBlocks: [],
          onApply: () => {},
          ...props,
        }),
      ),
    );
  }

  it('hides when news is unavailable or fast tier is unconfigured', async () => {
    await mount({ newsAvailable: false });
    expect(document.querySelector('[data-testid="ai-draft-from-articles"]')).toBeNull();

    mockStatus.fast = false;
    act(() => root.unmount());
    document.body.innerHTML = '';
    await mount({ newsAvailable: true });
    expect(document.querySelector('[data-testid="ai-draft-from-articles"]')).toBeNull();
  });

  it('picks articles, generates draft, edits intro, and inserts into editor on accept', async () => {
    const onApply = vi.fn();
    const existing: Block[] = [{ type: 'Divider', props: { id: 'existing-1' } }];
    await mount({ existingBlocks: existing, onApply });

    await act(async () => {
      document.querySelector<HTMLButtonElement>('[data-testid="ai-draft-from-articles"]')?.click();
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(350);
    });

    const checkboxes = document.querySelectorAll<HTMLInputElement>('input[type="checkbox"]');
    expect(checkboxes).toHaveLength(2);

    await act(async () => {
      checkboxes[0].click();
    });

    const generateBtn = [...document.querySelectorAll('button')].find(
      (b) => b.textContent?.trim() === en.editor.ai.draft_generate,
    );
    await act(async () => {
      generateBtn?.click();
    });

    expect(mockDraftFromArticles).toHaveBeenCalledWith(
      { article_ids: [11], tone: undefined },
      expect.any(AbortSignal),
    );
    expect(onApply).not.toHaveBeenCalled();

    const acceptBtn = [...document.querySelectorAll('button')].find(
      (b) => b.textContent?.trim() === en.editor.ai.draft_accept,
    );
    expect(acceptBtn).toBeDefined();
    await act(async () => {
      acceptBtn?.click();
    });

    expect(onApply).toHaveBeenCalledTimes(1);
    const applied = onApply.mock.calls[0][0];
    // Default mode with existing blocks is append.
    expect(applied.blocks[0].props.id).toBe('existing-1');
    expect(applied.blocks.some((b: Block) => b.type === 'ArticleCard')).toBe(true);
    expect(applied.subject).toBe('Science Monthly');
    expect(applied.preheader).toBe('Solar and ocean updates.');
  });

  it('displays AiQuotaError on 503 ai_not_configured', async () => {
    mockDraftFromArticles.mockRejectedValue(
      new HttpError('ai_not_configured', 503, null, { detail: 'ai_not_configured' }),
    );
    await mount();

    await act(async () => {
      document.querySelector<HTMLButtonElement>('[data-testid="ai-draft-from-articles"]')?.click();
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(350);
    });

    const checkboxes = document.querySelectorAll<HTMLInputElement>('input[type="checkbox"]');
    await act(async () => {
      checkboxes[0].click();
    });

    const generateBtn = [...document.querySelectorAll('button')].find(
      (b) => b.textContent?.trim() === en.editor.ai.draft_generate,
    );
    await act(async () => {
      generateBtn?.click();
    });

    expect(document.querySelector('[data-ai-error-code="ai_not_configured"]')).not.toBeNull();
  });
});
