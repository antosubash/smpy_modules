// @vitest-environment happy-dom
import type { RealtimeStatus } from '@simple-module-py/realtime';
import * as React from 'react';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { Plan, Status } from '../utils/types';

(globalThis as unknown as { React: unknown }).React = React;
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const useRealtimeMock = vi.fn();
const apiMock = vi.fn();
let realtimeStatus: RealtimeStatus = 'idle';

vi.mock('@simple-module-py/realtime', () => ({
  useRealtime: (opts: unknown) => {
    useRealtimeMock(opts);
    return { status: realtimeStatus };
  },
}));
vi.mock('../utils/api', () => ({
  BILLING_API: '/api/billing',
  api: (...args: unknown[]) => apiMock(...args),
}));

const {
  BILLING_REALTIME_CHANNEL,
  BILLING_RELOAD_ONLY,
  POLL_INTERVAL_MS,
  POLL_MAX_TRIES,
  POLL_REQUEST_TIMEOUT_MS,
  REALTIME_TIMEOUT_MS,
  useCheckoutPolling,
} = await import('./useCheckoutPolling');

const FREE_PLAN = { id: 1, key: 'free', name: 'Free', is_default: true } as Plan;

function makeStatus(activated: boolean): Status {
  return {
    plan: FREE_PLAN,
    subscription: activated
      ? {
          status: 'active',
          interval: 'month',
          quantity: 1,
          trial_end: null,
          current_period_end: '2026-11-01T00:00:00Z',
          cancel_at_period_end: false,
          has_provider_subscription: true,
        }
      : null,
    seats: { used: 1, limit: null },
    provider: 'stripe',
    checkout_available: true,
    portal_available: true,
  };
}

const tick = (ms: number) =>
  act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });

let lastState: 'idle' | 'waiting' | 'timeout' = 'idle';

function Harness(props: {
  active: boolean;
  subject?: string;
  status?: Status;
  restore?: boolean;
  onActivated: () => void;
}) {
  lastState = useCheckoutPolling(props.active, 'csrf-tok', props.onActivated, {
    subject: props.subject,
    status: props.status,
    restore: props.restore,
  });
  return null;
}

describe('useCheckoutPolling — realtime invalidation with polling fallback', () => {
  let root: Root | undefined;
  let onActivated: ReturnType<typeof vi.fn<() => void>>;

  beforeEach(() => {
    vi.useFakeTimers();
    useRealtimeMock.mockReset();
    apiMock.mockReset();
    onActivated = vi.fn();
    realtimeStatus = 'idle';
    lastState = 'idle';
  });

  afterEach(() => {
    act(() => root?.unmount());
    root = undefined;
    vi.useRealTimers();
  });

  async function render(opts: {
    active?: boolean;
    subject?: string;
    activated?: boolean;
    restore?: boolean;
  }) {
    if (!root) root = createRoot(document.createElement('div'));
    await act(async () => {
      root?.render(
        <Harness
          active={opts.active ?? true}
          subject={opts.subject ?? 'acme'}
          status={makeStatus(opts.activated ?? false)}
          restore={opts.restore}
          onActivated={onActivated}
        />,
      );
    });
  }

  it('subscribes to billing realtime (including subject/realtime) even when idle', async () => {
    realtimeStatus = 'open';
    await render({ active: false });

    expect(lastState).toBe('idle');
    expect(useRealtimeMock).toHaveBeenCalledWith({
      channel: BILLING_REALTIME_CHANNEL,
      key: 'acme',
      only: BILLING_RELOAD_ONLY,
    });
    expect(BILLING_RELOAD_ONLY).toEqual(expect.arrayContaining(['subject', 'realtime']));
    await tick(REALTIME_TIMEOUT_MS);
    expect(apiMock).not.toHaveBeenCalled();
  });

  it('stays idle when already activated and does not restart on later cancellation', async () => {
    realtimeStatus = 'open';
    await render({ activated: true });
    expect(lastState).toBe('idle');

    // Subscription later cancels while ?checkout=success remains in the URL.
    await render({ activated: false });
    expect(lastState).toBe('idle');
    await tick(REALTIME_TIMEOUT_MS);
    expect(apiMock).not.toHaveBeenCalled();
  });

  it('reconciles once on open, skips interval polling, and restarts on preserved component', async () => {
    realtimeStatus = 'open';
    apiMock.mockResolvedValue(makeStatus(false));

    await render({ active: false });
    expect(lastState).toBe('idle');

    await render({ active: true });
    expect(lastState).toBe('waiting');
    expect(apiMock).toHaveBeenCalledTimes(1);

    await tick(POLL_INTERVAL_MS * 5);
    expect(apiMock).toHaveBeenCalledTimes(1);

    await render({ activated: true });
    expect(lastState).toBe('idle');
  });

  it('discovers activation on final authoritative check before timeout', async () => {
    realtimeStatus = 'open';
    apiMock.mockResolvedValueOnce(makeStatus(false)).mockResolvedValueOnce(makeStatus(true));

    await render({});
    expect(apiMock).toHaveBeenCalledTimes(1);
    await tick(REALTIME_TIMEOUT_MS);
    expect(apiMock).toHaveBeenCalledTimes(2);
    expect(lastState).toBe('idle');
    expect(onActivated).toHaveBeenCalledTimes(1);
  });

  it('times out via hard deadline if the final realtime check stalls, ignoring late responses', async () => {
    realtimeStatus = 'open';
    let resolveFinal!: (s: Status) => void;
    apiMock.mockResolvedValueOnce(makeStatus(false)).mockImplementationOnce(
      () =>
        new Promise<Status>((resolve) => {
          resolveFinal = resolve;
        }),
    );

    await render({});
    await tick(REALTIME_TIMEOUT_MS + POLL_INTERVAL_MS);
    expect(lastState).toBe('timeout');

    await act(async () => {
      resolveFinal(makeStatus(true));
      await Promise.resolve();
    });
    expect(lastState).toBe('timeout');
    expect(onActivated).not.toHaveBeenCalled();

    // A late realtime reload still clears the timeout banner.
    await render({ activated: true });
    expect(lastState).toBe('idle');
  });

  it('preserves a single ~30s deadline across realtime open/closed flaps', async () => {
    realtimeStatus = 'open';
    apiMock.mockResolvedValue(makeStatus(false));
    await render({});

    await tick(10_000);
    realtimeStatus = 'closed';
    await render({});

    await tick(10_000);
    realtimeStatus = 'open';
    await render({});

    await tick(10_000);
    expect(lastState).toBe('timeout');
  });

  it('cancels pending requests on subject switch and enforces absolute hard deadline across flaps', async () => {
    realtimeStatus = 'open';
    let resolveA!: (s: Status) => void;
    apiMock
      .mockImplementationOnce(
        () =>
          new Promise<Status>((r) => {
            resolveA = r;
          }),
      )
      .mockImplementation(() => new Promise<Status>(() => {}));

    await render({ subject: 'org-a' });
    await render({ subject: 'org-b' });
    await act(async () => {
      resolveA(makeStatus(true));
      await Promise.resolve();
    });
    expect(lastState).toBe('waiting');
    expect(onActivated).not.toHaveBeenCalled();

    // Flap across the 30s..32s grace window with unresolved requests: must time out at 32s.
    await tick(REALTIME_TIMEOUT_MS);
    realtimeStatus = 'closed';
    await render({ subject: 'org-b' });
    await tick(1_000);
    realtimeStatus = 'open';
    await render({ subject: 'org-b' });
    await tick(1_000);
    expect(lastState).toBe('timeout');
  });

  it('falls back to sequential polling in restore mode and aborts stalled requests', async () => {
    realtimeStatus = 'open';
    let firstSignal: AbortSignal | undefined;
    apiMock.mockImplementationOnce(
      (_url: string, _csrf: string, init?: { signal?: AbortSignal }) => {
        firstSignal = init?.signal;
        return new Promise<Status>((_resolve, reject) => {
          init?.signal?.addEventListener('abort', () => reject(new Error('aborted')));
        });
      },
    );
    apiMock.mockResolvedValueOnce(makeStatus(true));

    await render({ restore: true });
    await tick(POLL_INTERVAL_MS * 2);
    // Still only 1 in-flight request before the per-request timeout expires.
    expect(apiMock).toHaveBeenCalledTimes(1);
    expect(firstSignal?.aborted).toBe(false);

    // After request timeout + next interval, first request aborts and retry activates.
    await tick(POLL_REQUEST_TIMEOUT_MS + POLL_INTERVAL_MS);
    expect(firstSignal?.aborted).toBe(true);
    expect(apiMock).toHaveBeenCalledTimes(2);
    expect(lastState).toBe('idle');
    expect(onActivated).toHaveBeenCalledTimes(1);
  });

  it('times out after polling budget when realtime is closed', async () => {
    realtimeStatus = 'closed';
    apiMock.mockResolvedValue(makeStatus(false));

    await render({});
    await tick(POLL_INTERVAL_MS * POLL_MAX_TRIES);
    expect(apiMock).toHaveBeenCalledTimes(POLL_MAX_TRIES);
    expect(lastState).toBe('timeout');
    expect(onActivated).not.toHaveBeenCalled();
  });
});
