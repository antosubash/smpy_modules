import { useRealtime } from '@simple-module-py/realtime';
import { useEffect, useRef, useState } from 'react';
import { api, BILLING_API } from '../utils/api';
import { isActivated } from '../utils/format';
import type { Status } from '../utils/types';

export const BILLING_REALTIME_CHANNEL = 'billing.subscription';
export const BILLING_RELOAD_ONLY = [
  'status',
  'usage',
  'restore',
  'can_manage',
  'subject',
  'realtime',
];

export const POLL_INTERVAL_MS = 2000;
export const POLL_MAX_TRIES = 15;
export const POLL_REQUEST_TIMEOUT_MS = 5000;
export const REALTIME_TIMEOUT_MS = POLL_INTERVAL_MS * POLL_MAX_TRIES;

export type CheckoutWaitState = 'idle' | 'waiting' | 'timeout';

export interface CheckoutPollingOptions {
  subject?: string;
  status?: Status;
  /** Suspended-org restore mode: realtime tenant binding may not match the
   *  suspended org, so keep polling active instead of waiting on SSE. */
  restore?: boolean;
}

interface WaitCycle {
  id: number;
  deadline: number;
}

async function fetchActivated(csrf: string): Promise<boolean> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), POLL_REQUEST_TIMEOUT_MS);
  try {
    const status = await api<Status>(`${BILLING_API}/status`, csrf, { signal: controller.signal });
    return isActivated(status);
  } catch {
    return false;
  } finally {
    clearTimeout(timer);
  }
}

function hardRemainingMs(deadline: number): number {
  return Math.max(0, deadline + POLL_INTERVAL_MS - Date.now());
}

/**
 * Subscribe to the billing subject's realtime invalidation channel so webhook
 * updates reload ``status``/``usage`` live. After Stripe redirects back with
 * ``?checkout=success``, wait for activation via realtime (with an authoritative
 * status catch-up when the stream opens and before timing out) or fall back to
 * sequential polling of ``/api/billing/status`` when realtime is unavailable,
 * disconnected, or in restore mode; give up after ~30s total.
 */
export function useCheckoutPolling(
  active: boolean,
  csrf: string,
  onActivated: () => void,
  options?: CheckoutPollingOptions,
): CheckoutWaitState {
  const subject = options?.subject;
  const currentStatus = options?.status;
  const restore = options?.restore ?? false;
  const activated = currentStatus ? isActivated(currentStatus) : false;

  const { status: realtimeStatus } = useRealtime({
    channel: BILLING_REALTIME_CHANNEL,
    key: subject,
    only: BILLING_RELOAD_ONLY,
  });
  const isRealtimeOpen = Boolean(subject) && !restore && realtimeStatus === 'open';

  const nextCycleIdRef = useRef(1);
  const [cycle, setCycle] = useState<WaitCycle | null>(() =>
    active && !activated ? { id: 1, deadline: Date.now() + REALTIME_TIMEOUT_MS } : null,
  );
  const [state, setState] = useState<CheckoutWaitState>(active && !activated ? 'waiting' : 'idle');
  const reconciledCycleRef = useRef<number | null>(null);
  const prevRef = useRef({ active, subject });
  const onActivatedRef = useRef(onActivated);
  onActivatedRef.current = onActivated;

  // Manage checkout wait cycles: start a new cycle only when checkout transitions
  // active=false -> true or subject changes, never when an already-completed
  // checkout's subscription later cancels while ?checkout=success stays in the URL.
  useEffect(() => {
    const prev = prevRef.current;
    const subjectChanged = prev.subject !== subject;
    const becameActive = !prev.active && active;
    prevRef.current = { active, subject };

    if (!active || activated) {
      reconciledCycleRef.current = null;
      setCycle(null);
      setState('idle');
      return;
    }
    if (subjectChanged || becameActive) {
      reconciledCycleRef.current = null;
      nextCycleIdRef.current += 1;
      setCycle({ id: nextCycleIdRef.current, deadline: Date.now() + REALTIME_TIMEOUT_MS });
      setState('waiting');
    }
  }, [active, activated, subject]);

  // Reconcile once via JSON status when the stream opens for the active cycle.
  useEffect(() => {
    if (
      !cycle ||
      !isRealtimeOpen ||
      state !== 'waiting' ||
      reconciledCycleRef.current === cycle.id
    ) {
      return;
    }
    reconciledCycleRef.current = cycle.id;
    let cancelled = false;
    void fetchActivated(csrf).then((done) => {
      if (!cancelled && done) {
        setCycle(null);
        setState('idle');
        onActivatedRef.current();
      }
    });
    return () => {
      cancelled = true;
    };
  }, [cycle, isRealtimeOpen, state, csrf]);

  // While waiting on an open realtime stream, honour the single checkout
  // deadline and perform one final authoritative status check before timing out,
  // bounded by an absolute hard deadline in case the final request stalls.
  useEffect(() => {
    if (!cycle || !isRealtimeOpen || state !== 'waiting') return;
    let cancelled = false;
    const remaining = Math.max(0, cycle.deadline - Date.now());
    const hardDeadlineTimer = setTimeout(() => {
      if (!cancelled) {
        cancelled = true;
        setState('timeout');
      }
    }, hardRemainingMs(cycle.deadline));
    const timer = setTimeout(() => {
      void fetchActivated(csrf).then((done) => {
        if (cancelled) return;
        clearTimeout(hardDeadlineTimer);
        if (done) {
          setCycle(null);
          setState('idle');
          onActivatedRef.current();
        } else {
          setState('timeout');
        }
      });
    }, remaining);
    return () => {
      cancelled = true;
      clearTimeout(timer);
      clearTimeout(hardDeadlineTimer);
    };
  }, [cycle, isRealtimeOpen, state, csrf]);

  // Fallback when realtime is absent, disconnected, or in restore mode:
  // poll /api/billing/status sequentially (no overlapping requests) against
  // the shared absolute checkout deadline.
  useEffect(() => {
    if (!cycle || isRealtimeOpen || state !== 'waiting') return;
    let cancelled = false;
    let pollTimer: ReturnType<typeof setTimeout> | undefined;

    const hardDeadlineTimer = setTimeout(() => {
      if (!cancelled) {
        cancelled = true;
        if (pollTimer !== undefined) clearTimeout(pollTimer);
        setState('timeout');
      }
    }, hardRemainingMs(cycle.deadline));

    const scheduleNext = () => {
      if (cancelled) return;
      const remaining = cycle.deadline - Date.now();
      const delay = Math.min(POLL_INTERVAL_MS, Math.max(0, remaining));
      pollTimer = setTimeout(async () => {
        const done = await fetchActivated(csrf);
        if (cancelled) return;
        if (done) {
          clearTimeout(hardDeadlineTimer);
          setCycle(null);
          setState('idle');
          onActivatedRef.current();
          return;
        }
        if (Date.now() >= cycle.deadline) {
          clearTimeout(hardDeadlineTimer);
          setState('timeout');
          return;
        }
        scheduleNext();
      }, delay);
    };

    scheduleNext();
    return () => {
      cancelled = true;
      if (pollTimer !== undefined) clearTimeout(pollTimer);
      clearTimeout(hardDeadlineTimer);
    };
  }, [cycle, isRealtimeOpen, state, csrf]);

  return state;
}
