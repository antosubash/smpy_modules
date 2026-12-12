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

  beforeEach(() => {
    vi.useFakeTimers();
    useRealtimeMock.mockReset();
    apiMock.mockReset();
    realtimeStatus = 'idle';
    lastState = 'idle';
  });

  afterEach(() => {
    act(() => root?.unmount());
    root = undefined;
    vi.useRealTimers();
  });

  async function render(props: Parameters<typeof Harness>[0]) {
    if (!root) root = createRoot(document.createElement('div'));
    await act(async () => {
      root?.render(<Harness {...props} />);
    });
  }

  it('subscribes to billing realtime (including subject/realtime) even when idle', async () => {
    realtimeStatus = 'open';
    await render({
      active: false,
      subject: 'acme',
      status: makeStatus(false),
      onActivated: vi.fn(),
    });

    expect(lastState).toBe('idle');
    expect(useRealtimeMock).toHaveBeenCalledWith({
      channel: BILLING_REALTIME_CHANNEL,
      key: 'acme',
      only: BILLING_RELOAD_ONLY,
    });
    expect(BILLING_RELOAD_ONLY).toContain('subject');
    expect(BILLING_RELOAD_ONLY).toContain('realtime');
    await act(async () => {
      await vi.advanceTimersByTimeAsync(REALTIME_TIMEOUT_MS);
    });
    expect(apiMock).not.toHaveBeenCalled();
  });

  it('returns idle immediately when status is already activated on checkout return', async () => {
    realtimeStatus = 'open';
    await render({ active: true, subject: 'acme', status: makeStatus(true), onActivated: vi.fn() });
    expect(lastState).toBe('idle');
    await act(async () => {
      await vi.advanceTimersByTimeAsync(REALTIME_TIMEOUT_MS);
    });
    expect(apiMock).not.toHaveBeenCalled();
  });

  it('reconciles once on open, skips interval polling, and restarts waiting on preserved component', async () => {
    realtimeStatus = 'open';
    const onActivated = vi.fn();
    apiMock.mockResolvedValue(makeStatus(false));

    await render({ active: false, subject: 'acme', status: makeStatus(false), onActivated });
    expect(lastState).toBe('idle');

    // Preserved Inertia component transitions active=false -> active=true.
    await render({ active: true, subject: 'acme', status: makeStatus(false), onActivated });
    expect(lastState).toBe('waiting');
    expect(apiMock).toHaveBeenCalledTimes(1);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(POLL_INTERVAL_MS * 5);
    });
    expect(apiMock).toHaveBeenCalledTimes(1);

    await render({ active: true, subject: 'acme', status: makeStatus(true), onActivated });
    expect(lastState).toBe('idle');
  });

  it('discovers activation on final authoritative check before timeout when realtime misses event', async () => {
    realtimeStatus = 'open';
    const onActivated = vi.fn();
    apiMock.mockResolvedValueOnce(makeStatus(false)).mockResolvedValueOnce(makeStatus(true));

    await render({ active: true, subject: 'acme', status: makeStatus(false), onActivated });
    expect(apiMock).toHaveBeenCalledTimes(1);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(REALTIME_TIMEOUT_MS);
    });
    expect(apiMock).toHaveBeenCalledTimes(2);
    expect(lastState).toBe('idle');
    expect(onActivated).toHaveBeenCalledTimes(1);
  });

  it('times out via hard deadline if the final realtime check stalls, ignoring late responses', async () => {
    realtimeStatus = 'open';
    const onActivated = vi.fn();
    let resolveFinal!: (s: Status) => void;
    apiMock.mockResolvedValueOnce(makeStatus(false)).mockImplementationOnce(
      () =>
        new Promise<Status>((resolve) => {
          resolveFinal = resolve;
        }),
    );

    await render({ active: true, subject: 'acme', status: makeStatus(false), onActivated });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(REALTIME_TIMEOUT_MS + POLL_INTERVAL_MS);
    });
    expect(lastState).toBe('timeout');

    await act(async () => {
      resolveFinal(makeStatus(true));
      await Promise.resolve();
    });
    expect(lastState).toBe('timeout');
    expect(onActivated).not.toHaveBeenCalled();

    // A late realtime reload still clears the timeout banner.
    await render({ active: true, subject: 'acme', status: makeStatus(true), onActivated });
    expect(lastState).toBe('idle');
  });

  it('preserves a single ~30s deadline across realtime open/closed flaps', async () => {
    realtimeStatus = 'open';
    apiMock.mockResolvedValue(makeStatus(false));
    await render({
      active: true,
      subject: 'acme',
      status: makeStatus(false),
      onActivated: vi.fn(),
    });

    await tick(10_000);
    realtimeStatus = 'closed';
    await render({
      active: true,
      subject: 'acme',
      status: makeStatus(false),
      onActivated: vi.fn(),
    });

    await tick(10_000);
    realtimeStatus = 'open';
    await render({
      active: true,
      subject: 'acme',
      status: makeStatus(false),
      onActivated: vi.fn(),
    });

    await tick(10_000);
    expect(lastState).toBe('timeout');
  });

  it('falls back to sequential polling in restore mode without overlapping requests', async () => {
    realtimeStatus = 'open';
    const onActivated = vi.fn();
    let resolveSlow!: (s: Status) => void;
    apiMock.mockImplementationOnce(
      () =>
        new Promise<Status>((resolve) => {
          resolveSlow = resolve;
        }),
    );
    apiMock.mockResolvedValueOnce(makeStatus(true));

    await render({
      active: true,
      subject: 'acme',
      status: makeStatus(false),
      restore: true,
      onActivated,
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(POLL_INTERVAL_MS * 3);
    });
    expect(apiMock).toHaveBeenCalledTimes(1);

    await act(async () => {
      resolveSlow(makeStatus(false));
      await vi.advanceTimersByTimeAsync(POLL_INTERVAL_MS);
    });
    expect(apiMock).toHaveBeenCalledTimes(2);
    expect(lastState).toBe('idle');
    expect(onActivated).toHaveBeenCalledTimes(1);
  });

  it('times out after polling budget when realtime is closed', async () => {
    realtimeStatus = 'closed';
    const onActivated = vi.fn();
    apiMock.mockResolvedValue(makeStatus(false));

    await render({ active: true, subject: 'acme', status: makeStatus(false), onActivated });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(POLL_INTERVAL_MS * POLL_MAX_TRIES);
    });
    expect(apiMock).toHaveBeenCalledTimes(POLL_MAX_TRIES);
    expect(lastState).toBe('timeout');
    expect(onActivated).not.toHaveBeenCalled();
  });
});
