/** Subscribe to a record type's realtime invalidation channel with a slow-poll fallback. */

import { useRealtime } from '@simple-module-py/realtime';
import { useEffect, useRef } from 'react';

export const RECORDS_TYPE_CHANNEL = 'records.type';
export const RECORDS_LIST_CHANNEL = 'records.records';

/** Slow fallback poll interval used only when realtime is absent or not open. */
export const FALLBACK_POLL_MS = 15_000;

/** Follow `<channel>:<typeKey>` for Inertia prop invalidations; returns whether the stream is open. */
export function useRecordsRealtime(channel: string, typeKey: string, only: string[]): boolean {
  const { status } = useRealtime({
    channel,
    key: typeKey,
    only,
  });
  return status === 'open';
}

/** Run a slow fallback poll only while `active` and realtime is not open. */
export function useFallbackPoll(
  active: boolean,
  isRealtimeOpen: boolean,
  onPoll: () => void,
): void {
  const callbackRef = useRef(onPoll);
  callbackRef.current = onPoll;

  useEffect(() => {
    if (!active || isRealtimeOpen) return;
    const id = setInterval(() => {
      callbackRef.current();
    }, FALLBACK_POLL_MS);
    return () => clearInterval(id);
  }, [active, isRealtimeOpen]);
}
