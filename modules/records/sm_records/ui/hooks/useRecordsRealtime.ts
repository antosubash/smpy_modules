/** Subscribe to a record type's realtime invalidation channel with a slow-poll fallback. */

import { type RealtimeStatus, useRealtime } from '@simple-module-py/realtime';
import { useEffect, useRef } from 'react';

export const RECORDS_REALTIME_CHANNEL = 'records.type';

/** Slow fallback poll interval used only when realtime is absent or not open. */
export const FALLBACK_POLL_MS = 15_000;

export type RecordsRealtimeState = {
  status: RealtimeStatus;
  isRealtimeOpen: boolean;
};

/** Follow `records.type:<typeKey>` for Inertia prop invalidations. */
export function useRecordsRealtime(typeKey: string, only: string[]): RecordsRealtimeState {
  const { status } = useRealtime({
    channel: RECORDS_REALTIME_CHANNEL,
    key: typeKey,
    only,
  });
  return { status, isRealtimeOpen: status === 'open' };
}

/** Run a slow fallback poll only while `active` and realtime is not open. */
export function useFallbackPoll(
  active: boolean,
  isRealtimeOpen: boolean,
  onPoll: () => void,
  intervalMs: number = FALLBACK_POLL_MS,
): void {
  const callbackRef = useRef(onPoll);
  callbackRef.current = onPoll;

  useEffect(() => {
    if (!active || isRealtimeOpen) return;
    const id = setInterval(() => {
      callbackRef.current();
    }, intervalMs);
    return () => clearInterval(id);
  }, [active, isRealtimeOpen, intervalMs]);
}
