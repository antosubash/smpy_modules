// @vitest-environment happy-dom
import * as React from 'react';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { ChatContextData, ChatMessage, PendingApprovalItem } from '../utils/types';
import { ChatPanel, type ChatPanelProps } from './ChatPanel';

vi.mock('@inertiajs/react', () => ({
  router: { visit: vi.fn(), on: vi.fn(() => () => {}) },
}));

(globalThis as unknown as { React: unknown }).React = React;
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const BASE_CONTEXT: ChatContextData = {
  agent_id: 'chat.assistant',
  drawer_enabled: true,
  ai_configured: true,
  providers: [
    { id: 'pagebuilder', title: 'PageBuilder' },
    { id: 'news', title: 'News' },
  ],
  suggested_prompts: [
    {
      id: 'p1',
      provider_id: 'news',
      provider_title: 'News',
      label: 'Summarize recent articles',
      prompt: 'Summarize the last 5 news articles.',
    },
  ],
};

function makeProps(overrides: Partial<ChatPanelProps> = {}): ChatPanelProps {
  return {
    context: BASE_CONTEXT,
    messages: [],
    pendingApprovals: [],
    streaming: false,
    error: null,
    onSendMessage: vi.fn(),
    onDecideApproval: vi.fn(),
    onCancel: vi.fn(),
    onClearError: vi.fn(),
    ...overrides,
  };
}

describe('ChatPanel', () => {
  let root: Root | undefined;
  let host: HTMLDivElement | undefined;

  afterEach(() => {
    act(() => root?.unmount());
    host?.remove();
    vi.clearAllMocks();
  });

  async function mount(node: React.ReactElement) {
    host = document.createElement('div');
    document.body.append(host);
    root = createRoot(host);
    await act(async () => {
      root?.render(node);
    });
  }

  it('renders generic empty state with providers and clickable suggested prompts', async () => {
    const onSendMessage = vi.fn();
    await mount(<ChatPanel {...makeProps({ onSendMessage })} />);

    const emptyState = host?.querySelector('[data-testid="chat-empty-state"]');
    expect(emptyState?.textContent).toContain('How can I help?');
    expect(emptyState?.textContent).toContain(
      'Ask questions or request help with the current page.',
    );
    expect(host?.textContent).toContain('PageBuilder');
    expect(host?.textContent).toContain('News');

    const promptBtn = Array.from(host?.querySelectorAll('button') ?? []).find((b) =>
      b.textContent?.includes('Summarize recent articles'),
    );
    expect(promptBtn).toBeDefined();
    await act(async () => {
      promptBtn?.click();
    });
    expect(onSendMessage).toHaveBeenCalledWith('Summarize the last 5 news articles.', undefined);
  });

  it('supports custom emptyTitle and block-level emptyDescription overrides without invalid HTML nesting', async () => {
    const node = (
      <ChatPanel
        {...makeProps({
          emptyTitle: 'Satellite Assistant',
          emptyDescription: (
            <div data-testid="custom-empty-desc">
              <p>Ask about imagery classification tasks.</p>
            </div>
          ),
        })}
      />
    );
    await mount(node);

    const emptyState = host?.querySelector('[data-testid="chat-empty-state"]');
    expect(emptyState?.textContent).toContain('Satellite Assistant');
    expect(emptyState?.textContent).not.toContain('How can I help?');
    const descWrapper = emptyState?.querySelector('[data-testid="chat-empty-description"]');
    expect(descWrapper?.tagName).toBe('DIV');
    expect(descWrapper?.querySelector('[data-testid="custom-empty-desc"]')?.textContent).toBe(
      'Ask about imagery classification tasks.',
    );
    expect(emptyState?.textContent).not.toContain(
      'Ask questions or request help with the current page.',
    );

    // Server-rendered markup must keep the block override inside the styled wrapper when parsed.
    const parsed = document.createElement('div');
    parsed.innerHTML = renderToStaticMarkup(node);
    const parsedWrapper = parsed.querySelector('[data-testid="chat-empty-description"]');
    expect(parsedWrapper?.querySelector('[data-testid="custom-empty-desc"]')?.textContent).toBe(
      'Ask about imagery classification tasks.',
    );
  });

  it('shows streaming messages, tool call pills, and stop button', async () => {
    const onCancel = vi.fn();
    const messages: ChatMessage[] = [
      { id: 'u1', role: 'user', content: 'List pages' },
      {
        id: 'a1',
        role: 'assistant',
        content: 'Here is [Home](/pagebuilder/1).',
        toolCalls: [
          {
            toolCallId: 'tc1',
            toolName: 'pagebuilder__list_pages',
            argsText: '{"limit":5}',
            status: 'completed',
          },
        ],
      },
    ];

    await mount(<ChatPanel {...makeProps({ messages, streaming: true, onCancel })} />);

    const pill = host?.querySelector('[data-testid="chat-tool-pill"]');
    expect(pill?.textContent).toContain('pagebuilder');
    expect(pill?.textContent).toContain('Used List pages');

    const link = host?.querySelector<HTMLAnchorElement>('a[href="/pagebuilder/1"]');
    expect(link).not.toBeNull();

    const stopBtn = host?.querySelector<HTMLButtonElement>('[data-testid="chat-stop-button"]');
    expect(stopBtn).not.toBeNull();
    await act(async () => {
      stopBtn?.click();
    });
    expect(onCancel).toHaveBeenCalledTimes(1);
  });

  it('renders HITL approval card and submits approve/deny decisions', async () => {
    const onDecideApproval = vi.fn();
    const approval: PendingApprovalItem = {
      interruptId: 'r1:tc2',
      toolCallId: 'tc2',
      toolName: 'news__create_draft_article',
      args: { title: 'Release Notes', locale: 'en' },
      runId: 'r1',
    };

    await mount(
      <ChatPanel
        {...makeProps({
          messages: [{ id: 'u1', role: 'user', content: 'Draft release notes' }],
          pendingApprovals: [approval],
          onDecideApproval,
        })}
      />,
    );

    const card = host?.querySelector('[data-testid="chat-approval-card"]');
    expect(card).not.toBeNull();
    expect(card?.textContent).toContain('Approval required');
    expect(card?.textContent).toContain('Release Notes');

    const approveBtn = Array.from(card?.querySelectorAll('button') ?? []).find(
      (b) => b.textContent?.trim() === 'Approve',
    );
    expect(approveBtn).toBeDefined();
    await act(async () => {
      approveBtn?.click();
    });
    expect(onDecideApproval).toHaveBeenCalledWith(approval, true, undefined, undefined);
  });

  it('shows unconfigured AI banner and disables composer when ai_configured is false', async () => {
    await mount(
      <ChatPanel
        {...makeProps({
          context: { ...BASE_CONTEXT, ai_configured: false },
        })}
      />,
    );

    const banner = host?.querySelector('[data-testid="chat-ai-unconfigured"]');
    expect(banner?.textContent).toContain('AI is not configured');
    expect(banner?.querySelector('a[href="/admin/ai/"]')).not.toBeNull();

    const textarea = host?.querySelector<HTMLTextAreaElement>(
      '[data-testid="chat-composer-input"]',
    );
    expect(textarea?.disabled).toBe(true);
  });

  it('copies conversation as Markdown when messages exist', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', {
      value: { writeText },
      configurable: true,
    });

    await mount(
      <ChatPanel
        {...makeProps({
          threadTitle: 'Release Summary',
          messages: [
            { id: 'u1', role: 'user', content: 'Summarize status' },
            { id: 'a1', role: 'assistant', content: 'All systems green.' },
          ],
        })}
      />,
    );

    const copyBtn = host?.querySelector<HTMLButtonElement>('[data-testid="chat-copy-markdown"]');
    expect(copyBtn).not.toBeNull();
    expect(host?.querySelector('[data-testid="chat-download-markdown"]')).not.toBeNull();

    await act(async () => {
      copyBtn?.click();
    });
    expect(writeText).toHaveBeenCalledWith(
      '# Release Summary\n\n## You\n\nSummarize status\n\n## Assistant\n\nAll systems green.\n',
    );
    expect(copyBtn?.textContent).toContain('Copied');
  });
});
