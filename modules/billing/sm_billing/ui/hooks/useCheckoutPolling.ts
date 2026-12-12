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
export const REALTIME_TIMEOUT_MS = POLL_INTERVAL_MS * POLL_MAX_TRIES;

export type CheckoutWaitState = 'idle' | 'waiting' | 'timeout';

export interface CheckoutPollingOptions {
  subject?: string;
  status?: Status;
  /** Suspended-org restore mode: realtime tenant binding may not match the
   *  suspended org, so keep polling active instead of waiting on SSE. */
  restore?: boolean;
}

async function fetchActivated(csrf: string): Promise<boolean> {
  try {
    const status = await api<Status>(`${BILLING_API}/status`, csrf);
    return isActivated(status);
  } catch {
    return false;
  }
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

  const [state, setState] = useState<CheckoutWaitState>(active && !activated ? 'waiting' : 'idle');
  const reconciledRef = useRef(false);
  const subjectRef = useRef(subject);
  const deadlineRef = useRef<number | null>(
    active && !activated ? Date.now() + REALTIME_TIMEOUT_MS : null,
  );
  const onActivatedRef = useRef(onActivated);
  onActivatedRef.current = onActivated;

  // Start or reset a checkout wait cycle when active/activated/subject changes
  // (including on preserved Inertia components that transition idle -> waiting).
  useEffect(() => {
    subjectRef.current = subject;
    if (!active || activated) {
      setState('idle');
      reconciledRef.current = false;
      deadlineRef.current = null;
      return;
    }
    reconciledRef.current = false;
    deadlineRef.current = Date.now() + REALTIME_TIMEOUT_MS;
    setState('waiting');
  }, [active, activated, subject]);

  // Reconcile once via JSON status when the stream opens: a fast webhook can
  // commit between the initial SSR snapshot and the SSE subscription handshake,
  // and using the JSON endpoint avoids racing Inertia's serialized reload queue.
  useEffect(() => {
    if (!active || activated || !isRealtimeOpen || state !== 'waiting' || reconciledRef.current) {
      return;
    }
    reconciledRef.current = true;
    let cancelled = false;
    void fetchActivated(csrf).then((done) => {
      if (!cancelled && done) {
        setState('idle');
        onActivatedRef.current();
      }
    });
    return () => {
      cancelled = true;
    };
  }, [active, activated, isRealtimeOpen, state, csrf]);

  // While waiting on an open realtime stream, honour the single checkout
  // deadline and perform one final authoritative status check before timing out,
  // bounded by a hard deadline in case the final request stalls.
  useEffect(() => {
    if (!active || activated || !isRealtimeOpen || state !== 'waiting') return;
    let cancelled = false;
    const deadline = deadlineRef.current ?? Date.now() + REALTIME_TIMEOUT_MS;
    const remaining = Math.max(0, deadline - Date.now());
    const hardDeadlineTimer = setTimeout(() => {
      if (!cancelled) {
        cancelled = true;
        setState('timeout');
      }
    }, remaining + POLL_INTERVAL_MS);
    const timer = setTimeout(() => {
      void fetchActivated(csrf).then((done) => {
        if (cancelled) return;
        clearTimeout(hardDeadlineTimer);
        if (done) {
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
  }, [active, activated, isRealtimeOpen, state, csrf]);

  // Fallback when realtime is absent, disconnected, or in restore mode:
  // poll /api/billing/status sequentially (no overlapping requests) against
  // the shared checkout deadline.
  useEffect(() => {
    if (!active || activated || isRealtimeOpen || state !== 'waiting') return;
    let cancelled = false;
    let pollTimer: ReturnType<typeof setTimeout> | undefined;
    const deadline = deadlineRef.current ?? Date.now() + REALTIME_TIMEOUT_MS;

    const hardDeadlineTimer = setTimeout(
      () => {
        if (!cancelled) {
          cancelled = true;
          if (pollTimer !== undefined) clearTimeout(pollTimer);
          setState('timeout');
        }
      },
      Math.max(0, deadline - Date.now()) + POLL_INTERVAL_MS,
    );

    const scheduleNext = () => {
      if (cancelled) return;
      const remaining = deadline - Date.now();
      const delay = Math.min(POLL_INTERVAL_MS, Math.max(0, remaining));
      pollTimer = setTimeout(async () => {
        const done = await fetchActivated(csrf);
        if (cancelled) return;
        if (done) {
          clearTimeout(hardDeadlineTimer);
          setState('idle');
          onActivatedRef.current();
          return;
        }
        if (Date.now() >= deadline) {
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
  }, [active, activated, isRealtimeOpen, state, csrf]);

  return state;
}
