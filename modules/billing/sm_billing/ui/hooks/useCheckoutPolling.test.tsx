// @vitest-environment happy-dom
import type { RealtimeStatus } from '@simple-module-py/realtime';
import * as React from 'react';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { Plan, Status } from '../utils/types';

(globalThis as unknown as { React: unknown }).React = React;
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const reloadMock = vi.fn();
const useRealtimeMock = vi.fn();
const apiMock = vi.fn();
let realtimeStatus: RealtimeStatus = 'idle';

vi.mock('@inertiajs/react', () => ({
  router: { reload: (...args: unknown[]) => reloadMock(...args) },
}));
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

const FREE_PLAN: Plan = {
  id: 1,
  key: 'free',
  name: 'Free',
  description: '',
  pricing_model: 'free',
  currency: 'eur',
  amount_month: null,
  amount_year: null,
  stripe_price_month: null,
  stripe_price_year: null,
  trial_days: 0,
  limits: {},
  features: [],
  is_default: true,
  is_public: true,
  sort_order: 0,
  archived_at: null,
};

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

let lastState: 'idle' | 'waiting' | 'timeout' = 'idle';

function Harness({
  active,
  subject,
  status,
  onActivated,
}: {
  active: boolean;
  subject?: string;
  status?: Status;
  onActivated: () => void;
}) {
  lastState = useCheckoutPolling(active, 'csrf-tok', onActivated, { subject, status });
  return null;
}

describe('useCheckoutPolling — realtime invalidation with polling fallback', () => {
  let root: Root | undefined;

  beforeEach(() => {
    vi.useFakeTimers();
    reloadMock.mockReset();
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

  it('subscribes to billing realtime even when not waiting for checkout', async () => {
    realtimeStatus = 'open';
    const onActivated = vi.fn();
    await render({ active: false, subject: 'acme', status: makeStatus(false), onActivated });

    expect(lastState).toBe('idle');
    expect(useRealtimeMock).toHaveBeenCalledWith({
      channel: BILLING_REALTIME_CHANNEL,
      key: 'acme',
      only: BILLING_RELOAD_ONLY,
    });
    expect(reloadMock).not.toHaveBeenCalled();
    vi.advanceTimersByTime(REALTIME_TIMEOUT_MS);
    expect(apiMock).not.toHaveBeenCalled();
  });

  it('returns idle immediately when status is already activated on checkout return', async () => {
    realtimeStatus = 'open';
    const onActivated = vi.fn();
    await render({ active: true, subject: 'acme', status: makeStatus(true), onActivated });

    expect(lastState).toBe('idle');
    expect(reloadMock).not.toHaveBeenCalled();
    vi.advanceTimersByTime(REALTIME_TIMEOUT_MS);
    expect(apiMock).not.toHaveBeenCalled();
  });

  it('reconciles once when realtime opens, skips polling, and clears waiting when status activates', async () => {
    realtimeStatus = 'connecting';
    const onActivated = vi.fn();
    await render({ active: true, subject: 'acme', status: makeStatus(false), onActivated });

    expect(lastState).toBe('waiting');
    expect(reloadMock).not.toHaveBeenCalled();

    // Stream opens: one catch-up reload fires, and polling stays disabled while open.
    realtimeStatus = 'open';
    await render({ active: true, subject: 'acme', status: makeStatus(false), onActivated });

    expect(reloadMock).toHaveBeenCalledTimes(1);
    expect(reloadMock).toHaveBeenCalledWith({ only: BILLING_RELOAD_ONLY });

    vi.advanceTimersByTime(POLL_INTERVAL_MS * 5);
    expect(apiMock).not.toHaveBeenCalled();
    expect(lastState).toBe('waiting');

    // Inertia reloads updated status from realtime invalidation -> waiting clears.
    await render({ active: true, subject: 'acme', status: makeStatus(true), onActivated });
    expect(lastState).toBe('idle');
  });

  it('times out after ~30s on an open realtime stream if no webhook arrives, and clears on late activation', async () => {
    realtimeStatus = 'open';
    const onActivated = vi.fn();
    await render({ active: true, subject: 'acme', status: makeStatus(false), onActivated });
    expect(lastState).toBe('waiting');

    await act(async () => {
      vi.advanceTimersByTime(REALTIME_TIMEOUT_MS);
    });
    expect(lastState).toBe('timeout');
    expect(apiMock).not.toHaveBeenCalled();

    // A late realtime reload still clears the timeout banner.
    await render({ active: true, subject: 'acme', status: makeStatus(true), onActivated });
    expect(lastState).toBe('idle');
  });

  it('falls back to polling when realtime is absent (idle) and stops on activation', async () => {
    realtimeStatus = 'idle';
    const onActivated = vi.fn();
    apiMock.mockResolvedValueOnce(makeStatus(false)).mockResolvedValueOnce(makeStatus(true));

    await render({ active: true, subject: 'acme', status: makeStatus(false), onActivated });
    expect(lastState).toBe('waiting');

    await act(async () => {
      await vi.advanceTimersByTimeAsync(POLL_INTERVAL_MS);
    });
    expect(apiMock).toHaveBeenCalledTimes(1);
    expect(lastState).toBe('waiting');

    await act(async () => {
      await vi.advanceTimersByTimeAsync(POLL_INTERVAL_MS);
    });
    expect(apiMock).toHaveBeenCalledTimes(2);
    expect(lastState).toBe('idle');
    expect(onActivated).toHaveBeenCalledTimes(1);
  });

  it('falls back to polling when realtime is closed and times out after max tries', async () => {
    realtimeStatus = 'closed';
    const onActivated = vi.fn();
    apiMock.mockResolvedValue(makeStatus(false));

    await render({ active: true, subject: 'acme', status: makeStatus(false), onActivated });
    expect(lastState).toBe('waiting');

    await act(async () => {
      await vi.advanceTimersByTimeAsync(POLL_INTERVAL_MS * POLL_MAX_TRIES);
    });
    expect(apiMock).toHaveBeenCalledTimes(POLL_MAX_TRIES);
    expect(lastState).toBe('timeout');
    expect(onActivated).not.toHaveBeenCalled();
  });
});
