// @vitest-environment happy-dom
/** Realtime push + fallback polling tests for images processing hooks (#551). */
import type { RealtimeStatus } from '@simple-module-py/realtime';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { act, mount } from '../page-tests/test-dom';
import type { PipelineOverview, RegroupJob } from '../utils/types';
import {
  IMAGES_COLLECTION_CHANNEL,
  IMAGES_EVENT_PIPELINE,
  IMAGES_EVENT_REGROUP,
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

  it('usePipelinePoll pushes on pipeline events and skips interval polling while open', async () => {
    realtimeStatus = 'open';
    getPipelineMock.mockResolvedValue(overview);
    const onRead = vi.fn();
    const view = await mount(<PipelineProbe onRead={onRead} />);
    await act(async () => {
      await Promise.resolve();
    });

    expect(useRealtimeMock).toHaveBeenLastCalledWith(
      expect.objectContaining({
        channel: IMAGES_COLLECTION_CHANNEL,
        key: 'coll-1',
        only: [],
      }),
    );
    // Catch-up read on open only; timer ticks do not poll while stream stays open.
    expect(getPipelineMock).toHaveBeenCalledTimes(1);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(PIPELINE_POLL_MS * 4);
    });
    expect(getPipelineMock).toHaveBeenCalledTimes(1);

    // Unrelated event is ignored; pipeline event triggers an immediate read.
    await act(async () => {
      latestOnEvent?.({
        channel: IMAGES_COLLECTION_CHANNEL,
        key: 'coll-1',
        event: IMAGES_EVENT_REGROUP,
      });
      await Promise.resolve();
    });
    expect(getPipelineMock).toHaveBeenCalledTimes(1);

    await act(async () => {
      latestOnEvent?.({
        channel: IMAGES_COLLECTION_CHANNEL,
        key: 'coll-1',
        event: IMAGES_EVENT_PIPELINE,
      });
      await Promise.resolve();
    });
    expect(getPipelineMock).toHaveBeenCalledTimes(2);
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

  it('useRegroupJob pushes on regroup events and skips timer polling while open', async () => {
    realtimeStatus = 'open';
    getRegroupMock.mockResolvedValueOnce(runningRegroup).mockResolvedValueOnce(doneRegroup);
    const onFinished = vi.fn();
    const view = await mount(<RegroupProbe onFinished={onFinished} />);
    await act(async () => {
      await Promise.resolve();
    });

    // Initial read runs; timer ticks do not poll while stream is open.
    const callsAfterMount = getRegroupMock.mock.calls.length;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(REGROUP_POLL_MS * 5);
    });
    expect(getRegroupMock).toHaveBeenCalledTimes(callsAfterMount);

    await act(async () => {
      latestOnEvent?.({
        channel: IMAGES_COLLECTION_CHANNEL,
        key: 'coll-1',
        event: IMAGES_EVENT_REGROUP,
      });
      await Promise.resolve();
    });
    expect(onFinished).toHaveBeenCalledTimes(1);
    await view.unmount();
  });
});
