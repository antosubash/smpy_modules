import { router } from '@inertiajs/react';
import { useRealtime } from '@simple-module-py/realtime';
import { useEffect, useRef, useState } from 'react';
import { api, BILLING_API } from '../utils/api';
import { isActivated } from '../utils/format';
import type { Status } from '../utils/types';

export const BILLING_REALTIME_CHANNEL = 'billing.subscription';
export const BILLING_RELOAD_ONLY = ['status', 'usage', 'restore', 'can_manage'];

export const POLL_INTERVAL_MS = 2000;
export const POLL_MAX_TRIES = 15;
export const REALTIME_TIMEOUT_MS = POLL_INTERVAL_MS * POLL_MAX_TRIES;

export type CheckoutWaitState = 'idle' | 'waiting' | 'timeout';

export interface CheckoutPollingOptions {
  subject?: string;
  status?: Status;
}

/**
 * Subscribe to the billing subject's realtime invalidation channel so webhook
 * updates reload ``status``/``usage`` live. After Stripe redirects back with
 * ``?checkout=success``, wait for activation via realtime (with one catch-up
 * reload when the stream opens) or fall back to polling ``/api/billing/status``
 * when realtime is unavailable or disconnected; give up after ~30s.
 */
export function useCheckoutPolling(
  active: boolean,
  csrf: string,
  onActivated: () => void,
  options?: CheckoutPollingOptions,
): CheckoutWaitState {
  const subject = options?.subject;
  const currentStatus = options?.status;
  const activated = currentStatus ? isActivated(currentStatus) : false;

  const { status: realtimeStatus } = useRealtime({
    channel: BILLING_REALTIME_CHANNEL,
    key: subject,
    only: BILLING_RELOAD_ONLY,
  });
  const isRealtimeOpen = Boolean(subject) && realtimeStatus === 'open';

  const [state, setState] = useState<CheckoutWaitState>(active && !activated ? 'waiting' : 'idle');
  const reconciledRef = useRef(false);
  const onActivatedRef = useRef(onActivated);
  onActivatedRef.current = onActivated;

  useEffect(() => {
    if (!active || activated) {
      setState('idle');
      reconciledRef.current = false;
    }
  }, [active, activated]);

  // Reconcile once when the stream first opens: a fast webhook can commit
  // between the initial SSR snapshot and the SSE subscription handshake.
  useEffect(() => {
    if (!active || activated || !isRealtimeOpen || reconciledRef.current) return;
    reconciledRef.current = true;
    router.reload({ only: BILLING_RELOAD_ONLY });
  }, [active, activated, isRealtimeOpen]);

  // While waiting on an open realtime stream, still time out after ~30s if no
  // webhook arrives so the banner does not spin indefinitely.
  useEffect(() => {
    if (!active || activated || !isRealtimeOpen || state !== 'waiting') return;
    const timer = setTimeout(() => {
      setState('timeout');
    }, REALTIME_TIMEOUT_MS);
    return () => clearTimeout(timer);
  }, [active, activated, isRealtimeOpen, state]);

  // Fallback when realtime is absent or not open: poll /api/billing/status.
  useEffect(() => {
    if (!active || activated || isRealtimeOpen || state !== 'waiting') return;
    let tries = 0;
    let cancelled = false;
    const timer = setInterval(async () => {
      tries += 1;
      try {
        const status = await api<Status>(`${BILLING_API}/status`, csrf);
        if (!cancelled && isActivated(status)) {
          clearInterval(timer);
          setState('idle');
          onActivatedRef.current();
          return;
        }
      } catch {
        // Transient; keep polling until the budget runs out.
      }
      if (tries >= POLL_MAX_TRIES && !cancelled) {
        clearInterval(timer);
        setState('timeout');
      }
    }, POLL_INTERVAL_MS);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [active, activated, isRealtimeOpen, state, csrf]);

  return state;
}
