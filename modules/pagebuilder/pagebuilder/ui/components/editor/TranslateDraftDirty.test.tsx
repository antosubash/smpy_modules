// @vitest-environment happy-dom
import * as React from 'react';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { EditorForm } from '../../hooks/useEditorForm';
import { usePageSchedule } from '../../hooks/usePageSchedule';
import {
  registerTranslateDraftControl,
  resetAiSlots,
  TranslateDraftSlot,
} from '../../utils/aiSlots';
import { TranslateDraftControl } from './TranslateDraftControl';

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

function ScheduleDirtyHarness() {
  const [publishAt, setPublishAt] = React.useState<string | null>(null);
  const [unpublishAt, setUnpublishAt] = React.useState<string | null>(null);
  const form = {
    pageId: 7,
    publishAt,
    setPublishAt,
    unpublishAt,
    setUnpublishAt,
  } as unknown as EditorForm;
  const schedule = usePageSchedule({
    form,
    setBusy: () => {},
    setMessage: () => {},
  });
  return (
    <>
      <button
        type="button"
        data-testid="edit-schedule"
        onClick={() => schedule.setPublishAt('2026-12-10T09:00')}
      >
        Edit schedule
      </button>
      <TranslateDraftSlot
        pageId={7}
        targetLocale="de"
        dirty={schedule.dirty}
        onTranslated={() => {}}
      />
    </>
  );
}

describe('TranslateDraftControl dirty guard and expectedUpdatedAt', () => {
  let root: Root | undefined;
  let host: HTMLDivElement | undefined;

  afterEach(() => {
    act(() => root?.unmount());
    host?.remove();
    root = undefined;
    host = undefined;
    resetAiSlots();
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
    registerTranslateDraftControl(TranslateDraftControl);
    pageProps = { ai: { chat: true } };
    await mount(<TranslateDraftSlot pageId={7} targetLocale="de" dirty onTranslated={() => {}} />);
    const btn = host?.querySelector<HTMLButtonElement>('[data-testid="translate-draft-button"]');
    expect(btn?.disabled).toBe(true);
    expect(host?.textContent).toContain('Save your changes');
  });

  it('sends expected_updated_at and prompts to reload instead of discarding dirty edits', async () => {
    vi.useFakeTimers();
    registerTranslateDraftControl(TranslateDraftControl);
    pageProps = { ai: { chat: true } };
    const onTranslated = vi.fn();

    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        jsonResponse(
          {
            id: 51,
            page_id: 7,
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
          id: 51,
          page_id: 7,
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
      <TranslateDraftSlot
        pageId={7}
        targetLocale="de"
        expectedUpdatedAt="2026-12-01T10:00:00Z"
        dirty={false}
        onTranslated={onTranslated}
        pollIntervalMs={50}
      />,
    );

    await act(async () => {
      host?.querySelector<HTMLButtonElement>('[data-testid="translate-draft-button"]')?.click();
    });

    const sentBody = JSON.parse(String(fetchMock.mock.calls[0]?.[1]?.body ?? '{}'));
    expect(sentBody).toEqual({ expected_updated_at: '2026-12-01T10:00:00Z' });

    // User makes unsaved edits while the job is still running.
    await mount(
      <TranslateDraftSlot
        pageId={7}
        targetLocale="de"
        expectedUpdatedAt="2026-12-01T10:00:00Z"
        dirty
        onTranslated={onTranslated}
        pollIntervalMs={50}
      />,
    );

    await act(async () => {
      await vi.advanceTimersByTimeAsync(50);
    });

    // Must NOT auto-reload and wipe unsaved edits.
    expect(onTranslated).not.toHaveBeenCalled();
    expect(host?.querySelector('[data-testid="translate-draft-ready"]')).not.toBeNull();

    // Clicking Reload triggers onTranslated.
    await act(async () => {
      host?.querySelector<HTMLButtonElement>('[data-testid="translate-draft-reload"]')?.click();
    });
    expect(onTranslated).toHaveBeenCalledTimes(1);
  });

  it('triggers the dirty guard when usePageSchedule has unsaved schedule edits', async () => {
    registerTranslateDraftControl(TranslateDraftControl);
    pageProps = { ai: { chat: true } };
    await mount(<ScheduleDirtyHarness />);

    const btnBefore = host?.querySelector<HTMLButtonElement>(
      '[data-testid="translate-draft-button"]',
    );
    expect(btnBefore?.disabled).toBe(false);

    await act(async () => {
      host?.querySelector<HTMLButtonElement>('[data-testid="edit-schedule"]')?.click();
    });

    const btnAfter = host?.querySelector<HTMLButtonElement>(
      '[data-testid="translate-draft-button"]',
    );
    expect(btnAfter?.disabled).toBe(true);
    expect(host?.textContent).toContain('Save your changes');
  });
});
