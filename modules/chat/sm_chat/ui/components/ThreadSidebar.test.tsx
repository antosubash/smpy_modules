// @vitest-environment happy-dom
import * as React from 'react';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { ThreadSummary } from '../utils/types';
import { ThreadSidebar, type ThreadSidebarProps } from './ThreadSidebar';

(globalThis as unknown as { React: unknown }).React = React;
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function makeThread(id: string, title: string): ThreadSummary {
  return {
    id,
    agent_id: 'chat.assistant',
    scope_type: null,
    scope_id: null,
    title,
    status: 'idle',
    usage: { input_tokens: 0, output_tokens: 0, requests: 0 },
    created_at: '2026-06-01T10:00:00Z',
    updated_at: '2026-06-01T10:00:00Z',
  };
}

function makeProps(overrides: Partial<ThreadSidebarProps> = {}): ThreadSidebarProps {
  return {
    threads: [makeThread('t1', 'Traffic Audit'), makeThread('t2', 'Newsletter Draft')],
    loading: false,
    activeThreadId: 't1',
    onSelect: vi.fn(),
    onNewChat: vi.fn(),
    onDelete: vi.fn(),
    onRename: vi.fn(),
    ...overrides,
  };
}

function setInputValue(input: HTMLInputElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set;
  setter?.call(input, value);
  input.dispatchEvent(new Event('input', { bubbles: true }));
}

describe('ThreadSidebar', () => {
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

  it('filters threads by title and clears the filter', async () => {
    await mount(<ThreadSidebar {...makeProps()} />);

    const filterInput = host?.querySelector<HTMLInputElement>('[data-testid="chat-thread-filter"]');
    expect(filterInput).not.toBeNull();

    await act(async () => {
      if (filterInput) setInputValue(filterInput, 'newsletter');
    });
    expect(host?.textContent).toContain('Newsletter Draft');
    expect(host?.textContent).not.toContain('Traffic Audit');

    await act(async () => {
      if (filterInput) setInputValue(filterInput, 'nonexistent');
    });
    expect(host?.querySelector('[data-testid="chat-thread-no-matches"]')).not.toBeNull();

    const clearBtn = host?.querySelector<HTMLButtonElement>(
      '[data-testid="chat-thread-filter-clear"]',
    );
    expect(clearBtn).not.toBeNull();
    await act(async () => {
      clearBtn?.click();
    });
    expect(host?.textContent).toContain('Traffic Audit');
    expect(host?.textContent).toContain('Newsletter Draft');
  });

  it('supports inline rename on Enter and cancels cleanly on Escape', async () => {
    const onRename = vi.fn();
    await mount(<ThreadSidebar {...makeProps({ onRename })} />);

    const renameButtons = host?.querySelectorAll<HTMLButtonElement>(
      '[data-testid="chat-thread-rename-btn"]',
    );
    expect(renameButtons?.length).toBe(2);

    // Start rename and cancel with Escape
    await act(async () => {
      renameButtons?.[0]?.click();
    });
    const inputEsc = host?.querySelector<HTMLInputElement>(
      '[data-testid="chat-thread-rename-input"]',
    );
    expect(inputEsc?.value).toBe('Traffic Audit');
    await act(async () => {
      if (inputEsc) {
        setInputValue(inputEsc, 'Should Cancel');
        inputEsc.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
      }
    });
    expect(onRename).not.toHaveBeenCalled();

    // Start rename and commit with Enter
    await act(async () => {
      host?.querySelector<HTMLButtonElement>('[data-testid="chat-thread-rename-btn"]')?.click();
    });
    const inputEnter = host?.querySelector<HTMLInputElement>(
      '[data-testid="chat-thread-rename-input"]',
    );
    await act(async () => {
      if (inputEnter) {
        setInputValue(inputEnter, 'Q4 Traffic Review');
        inputEnter.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
      }
    });
    expect(onRename).toHaveBeenCalledWith('t1', 'Q4 Traffic Review');
  });
});
