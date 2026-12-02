// @vitest-environment happy-dom
import * as React from 'react';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { AiSuggestionDialog } from './AiSuggestionDialog';

(globalThis as unknown as { React: unknown }).React = React;
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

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

function OpenerHarness({ onDiscard }: { onDiscard: () => void }) {
  const [open, setOpen] = React.useState(false);
  return (
    <>
      <button type="button" id="ai-opener" onClick={() => setOpen(true)}>
        Open suggestion
      </button>
      <AiSuggestionDialog
        open={open}
        onOpenChange={setOpen}
        suggestion="Draft text"
        onAccept={vi.fn()}
        onDiscard={onDiscard}
      />
    </>
  );
}

describe('AiSuggestionDialog', () => {
  let root: Root | undefined;
  let host: HTMLDivElement | undefined;

  afterEach(() => {
    act(() => root?.unmount());
    host?.remove();
  });

  async function mount(props: React.ComponentProps<typeof AiSuggestionDialog>) {
    host = document.createElement('div');
    document.body.append(host);
    root = createRoot(host);
    await act(async () => {
      root?.render(<AiSuggestionDialog {...props} />);
    });
  }

  it('displays the suggestion, allows editing, and passes edited text to onAccept', async () => {
    const onAccept = vi.fn();
    const onOpenChange = vi.fn();
    await mount({
      open: true,
      onOpenChange,
      suggestion: 'Initial AI draft',
      onAccept,
    });

    const textarea = document.body.querySelector<HTMLTextAreaElement>('textarea');
    expect(textarea?.value).toBe('Initial AI draft');

    await act(async () => {
      if (textarea) setTextareaValue(textarea, 'Edited AI draft');
    });

    const acceptBtn = findButton('Accept');
    expect(acceptBtn).toBeDefined();
    await act(async () => {
      acceptBtn?.click();
    });
    expect(onAccept).toHaveBeenCalledWith('Edited AI draft');
  });

  it('calls onDiscard and closes when Discard is clicked', async () => {
    const onDiscard = vi.fn();
    const onOpenChange = vi.fn();
    await mount({
      open: true,
      onOpenChange,
      suggestion: 'Some draft',
      onAccept: vi.fn(),
      onDiscard,
    });

    const discardBtn = findButton('Discard');
    expect(discardBtn).toBeDefined();
    await act(async () => {
      discardBtn?.click();
    });
    expect(onDiscard).toHaveBeenCalledTimes(1);
    expect(onOpenChange).toHaveBeenCalledWith(false);
  });

  it('shows loading state and disables Accept and Regenerate', async () => {
    const onRegenerate = vi.fn();
    await mount({
      open: true,
      onOpenChange: vi.fn(),
      suggestion: '',
      onAccept: vi.fn(),
      onRegenerate,
      loading: true,
    });

    expect(document.body.textContent).toContain('Generating suggestion…');
    expect(document.body.querySelector('textarea')).toBeNull();
    expect(findButton('Accept')?.disabled).toBe(true);
    expect(findButton('Regenerate')?.disabled).toBe(true);
  });

  it('invokes onRegenerate when the Regenerate button is clicked', async () => {
    const onRegenerate = vi.fn();
    await mount({
      open: true,
      onOpenChange: vi.fn(),
      suggestion: 'First try',
      onAccept: vi.fn(),
      onRegenerate,
    });

    const regenBtn = findButton('Regenerate');
    expect(regenBtn).toBeDefined();
    await act(async () => {
      regenBtn?.click();
    });
    expect(onRegenerate).toHaveBeenCalledTimes(1);
  });

  it('renders inline AiQuotaError when error is provided', async () => {
    await mount({
      open: true,
      onOpenChange: vi.fn(),
      suggestion: '',
      onAccept: vi.fn(),
      error: {
        status: 402,
        body: {
          detail: 'quota_exceeded',
          meter: 'ai.requests',
          used: 5,
          limit: 5,
          resets_at: null,
        },
      },
    });

    const alert = document.body.querySelector('[role="alert"]');
    expect(alert).not.toBeNull();
    expect(alert?.textContent).toContain('AI quota reached');
    expect(alert?.textContent).toContain('AI requests limit reached (5/5).');
  });

  it('restores focus to the opener button when Discard is clicked', async () => {
    const onDiscard = vi.fn();
    host = document.createElement('div');
    document.body.append(host);
    root = createRoot(host);
    await act(async () => {
      root?.render(<OpenerHarness onDiscard={onDiscard} />);
    });

    const opener = host.querySelector<HTMLButtonElement>('#ai-opener');
    expect(opener).not.toBeNull();
    await act(async () => {
      opener?.focus();
      opener?.click();
    });

    const discardBtn = findButton('Discard');
    expect(discardBtn).toBeDefined();
    await act(async () => {
      discardBtn?.click();
    });

    expect(onDiscard).toHaveBeenCalledTimes(1);
    await vi.waitFor(() => {
      expect(document.activeElement).toBe(opener);
    });
  });

  it('resets stale user edits when regeneration completes with identical suggestion text', async () => {
    const props = {
      open: true,
      onOpenChange: vi.fn(),
      suggestion: 'Suggestion A',
      onAccept: vi.fn(),
      onRegenerate: vi.fn(),
      loading: false,
    };
    await mount(props);

    const textarea = document.body.querySelector<HTMLTextAreaElement>('textarea');
    expect(textarea?.value).toBe('Suggestion A');
    await act(async () => {
      if (textarea) setTextareaValue(textarea, 'User edit B');
    });
    expect(textarea?.value).toBe('User edit B');

    await act(async () => {
      root?.render(<AiSuggestionDialog {...props} loading />);
    });
    await act(async () => {
      root?.render(<AiSuggestionDialog {...props} loading={false} suggestion="Suggestion A" />);
    });

    const refreshed = document.body.querySelector<HTMLTextAreaElement>('textarea');
    expect(refreshed?.value).toBe('Suggestion A');
  });
});
