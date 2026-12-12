// @vitest-environment happy-dom
/** Realtime push + fallback polling tests for images processing hooks (#551). */
import type { RealtimeStatus } from '@simple-module-py/realtime';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { act, mount } from '../page-tests/test-dom';
import type { PipelineOverview, RegroupJob } from '../utils/types';
import {
  IMAGES_COLLECTION_JOBS_CHANNEL,
  IMAGES_EVENT_PIPELINE,
  IMAGES_EVENT_REGROUP,
  REALTIME_RECONCILE_MS,
} from './useCollectionRealtime';

const useRealtimeMock = vi.fn();
let realtimeStatus: RealtimeStatus = 'idle';
let latestOnEvent: ((event: { channel: string; key: string; event: string }) => void) | undefined;

vi.mock('@simple-module-py/realtime', () => ({
  useRealtime: (opts: {
    channel: string;
    key?: string;
    only: string[];
    onEvent?: (event: { channel: string; key: string; event: string }) => void;
  }) => {
    useRealtimeMock(opts);
    latestOnEvent = opts.onEvent;
    return { status: realtimeStatus };
  },
}));

const getPipelineMock = vi.fn();
vi.mock('../utils/api', () => ({
  getPipeline: (...args: unknown[]) => getPipelineMock(...args),
}));

const getRegroupMock = vi.fn();
vi.mock('../utils/api-groups', () => ({
  getRegroup: (...args: unknown[]) => getRegroupMock(...args),
}));

const { PIPELINE_POLL_MS, usePipelinePoll } = await import('./usePipelinePoll');
const { POLL_MS: REGROUP_POLL_MS, useRegroupJob } = await import('./useRegroupJob');

function PipelineProbe({ onRead }: { onRead: (next: PipelineOverview) => void }) {
  usePipelinePoll('coll-1', true, onRead);
  return <div />;
}

function RegroupProbe({ onFinished }: { onFinished?: () => void }) {
  const { job } = useRegroupJob('job-1', onFinished, 'coll-1');
  return <output data-status={job?.status ?? ''} />;
}

const overview = { pending: 1, status: {} } as PipelineOverview;
const runningRegroup = { id: 'job-1', status: 'running', scanned: 1, assigned: 0 } as RegroupJob;
const doneRegroup = { id: 'job-1', status: 'completed', scanned: 2, assigned: 2 } as RegroupJob;

describe('images realtime processing hooks', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    useRealtimeMock.mockReset();
    getPipelineMock.mockReset();
    getRegroupMock.mockReset();
    realtimeStatus = 'idle';
    latestOnEvent = undefined;
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('usePipelinePoll pushes on pipeline events, coalesces in-flight reads, and reconciles slowly while open', async () => {
    realtimeStatus = 'open';
    let resolveFirst!: (v: PipelineOverview) => void;
    const first = new Promise<PipelineOverview>((r) => {
      resolveFirst = r;
    });
    const doneOverview = { pending: 0, status: {} } as PipelineOverview;
    getPipelineMock.mockReturnValueOnce(first).mockResolvedValue(doneOverview);
    const onRead = vi.fn();
    const view = await mount(<PipelineProbe onRead={onRead} />);
    await act(async () => {
      await Promise.resolve();
    });

    expect(useRealtimeMock).toHaveBeenLastCalledWith(
      expect.objectContaining({
        channel: IMAGES_COLLECTION_JOBS_CHANNEL,
        key: 'coll-1',
        only: [],
      }),
    );
    expect(getPipelineMock).toHaveBeenCalledTimes(1);

    // Unrelated event is ignored; pipeline event arriving while in-flight queues one trailing read.
    await act(async () => {
      latestOnEvent?.({
        channel: IMAGES_COLLECTION_JOBS_CHANNEL,
        key: 'coll-1',
        event: IMAGES_EVENT_REGROUP,
      });
      latestOnEvent?.({
        channel: IMAGES_COLLECTION_JOBS_CHANNEL,
        key: 'coll-1',
        event: IMAGES_EVENT_PIPELINE,
      });
      resolveFirst(overview);
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(getPipelineMock).toHaveBeenCalledTimes(2);
    expect(onRead).toHaveBeenLastCalledWith(doneOverview);

    // No fast interval polls while stream is open, but safety-net reconciliation fires at REALTIME_RECONCILE_MS.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(PIPELINE_POLL_MS * 3);
    });
    expect(getPipelineMock).toHaveBeenCalledTimes(2);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(REALTIME_RECONCILE_MS);
    });
    expect(getPipelineMock).toHaveBeenCalledTimes(3);
    await view.unmount();
  });

  it('usePipelinePoll falls back to interval polling when realtime is idle', async () => {
    realtimeStatus = 'idle';
    getPipelineMock.mockResolvedValue(overview);
    const view = await mount(<PipelineProbe onRead={vi.fn()} />);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(PIPELINE_POLL_MS * 2);
    });
    expect(getPipelineMock).toHaveBeenCalledTimes(2);
    await view.unmount();
  });

  it('useRegroupJob pushes on regroup events, retries errors while open, and calls onFinished once', async () => {
    realtimeStatus = 'open';
    getRegroupMock
      .mockResolvedValueOnce(runningRegroup)
      .mockRejectedValueOnce(new Error('transient'))
      .mockResolvedValueOnce(doneRegroup);
    const onFinished = vi.fn();
    const view = await mount(<RegroupProbe onFinished={onFinished} />);
    await act(async () => {
      await Promise.resolve();
    });

    // Fast polling is suspended while stream stays open.
    const callsAfterMount = getRegroupMock.mock.calls.length;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(REGROUP_POLL_MS * 4);
    });
    expect(getRegroupMock).toHaveBeenCalledTimes(callsAfterMount);

    // Event triggers fetch that fails transiently; backoff timer still retries while open and completes.
    await act(async () => {
      latestOnEvent?.({
        channel: IMAGES_COLLECTION_JOBS_CHANNEL,
        key: 'coll-1',
        event: IMAGES_EVENT_REGROUP,
      });
      await Promise.resolve();
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(REGROUP_POLL_MS);
    });
    expect(onFinished).toHaveBeenCalledTimes(1);
    await view.unmount();
  });
});
