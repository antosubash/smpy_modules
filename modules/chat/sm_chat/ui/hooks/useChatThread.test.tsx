// @vitest-environment happy-dom
import * as React from 'react';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { ThreadSummary } from '../utils/types';

const listThreadsMock = vi.fn<() => Promise<ThreadSummary[]>>();
const renameThreadMock = vi.fn<(id: string, title: string) => Promise<ThreadSummary>>();

vi.mock('../utils/api', () => ({
  listThreads: () => listThreadsMock(),
  renameThread: (id: string, title: string) => renameThreadMock(id, title),
  cancelThread: vi.fn(),
  createThread: vi.fn(),
  deleteThread: vi.fn(),
  getThread: vi.fn(),
}));

import { type UseChatThreadResult, useChatThread } from './useChatThread';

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

function Harness({
  enabled = true,
  onValue,
}: {
  enabled?: boolean;
  onValue: (value: UseChatThreadResult) => void;
}) {
  onValue(useChatThread({ enabled }));
  return null;
}

describe('useChatThread.renameThread', () => {
  let root: Root | undefined;
  let host: HTMLDivElement | undefined;

  afterEach(() => {
    act(() => root?.unmount());
    host?.remove();
    vi.clearAllMocks();
  });

  it('ignores stale rename responses that resolve out of order', async () => {
    listThreadsMock.mockResolvedValue([makeThread('t1', 'Original')]);

    let resolveFirst!: (t: ThreadSummary) => void;
    let resolveSecond!: (t: ThreadSummary) => void;
    renameThreadMock
      .mockImplementationOnce(
        () =>
          new Promise((r) => {
            resolveFirst = r;
          }),
      )
      .mockImplementationOnce(
        () =>
          new Promise((r) => {
            resolveSecond = r;
          }),
      );

    let latest!: UseChatThreadResult;
    host = document.createElement('div');
    document.body.append(host);
    root = createRoot(host);
    await act(async () => {
      root?.render(
        <Harness
          onValue={(v) => {
            latest = v;
          }}
        />,
      );
    });
    expect(latest.threads[0]?.title).toBe('Original');

    let p1!: Promise<void>;
    let p2!: Promise<void>;
    await act(async () => {
      p1 = latest.renameThread('t1', 'First');
      p2 = latest.renameThread('t1', 'Second');
    });

    await act(async () => {
      resolveSecond(makeThread('t1', 'Second'));
      await p2;
    });
    expect(latest.threads[0]?.title).toBe('Second');

    await act(async () => {
      resolveFirst(makeThread('t1', 'First'));
      await p1;
    });
    expect(latest.threads[0]?.title).toBe('Second');
  });

  it('prevents an older listThreads refresh from overwriting a newer rename', async () => {
    let resolveStaleRefresh!: (rows: ThreadSummary[]) => void;
    listThreadsMock.mockResolvedValueOnce([makeThread('t1', 'Original')]).mockImplementationOnce(
      () =>
        new Promise((r) => {
          resolveStaleRefresh = r;
        }),
    );
    renameThreadMock.mockResolvedValueOnce(makeThread('t1', 'Renamed'));

    let latest!: UseChatThreadResult;
    const capture = (v: UseChatThreadResult) => {
      latest = v;
    };
    host = document.createElement('div');
    document.body.append(host);
    root = createRoot(host);
    await act(async () => {
      root?.render(<Harness enabled={true} onValue={capture} />);
    });
    expect(latest.threads[0]?.title).toBe('Original');

    // Trigger a second listThreads refresh that stays in flight
    await act(async () => {
      root?.render(<Harness enabled={false} onValue={capture} />);
    });
    await act(async () => {
      root?.render(<Harness enabled={true} onValue={capture} />);
    });

    // Rename succeeds while the older refresh is still pending
    await act(async () => {
      await latest.renameThread('t1', 'Renamed');
    });
    expect(latest.threads[0]?.title).toBe('Renamed');

    // Stale refresh resolves afterwards: must not revert title and must clear loading
    await act(async () => {
      resolveStaleRefresh([makeThread('t1', 'Original')]);
    });
    expect(latest.threads[0]?.title).toBe('Renamed');
    expect(latest.threadsLoading).toBe(false);
  });
});
