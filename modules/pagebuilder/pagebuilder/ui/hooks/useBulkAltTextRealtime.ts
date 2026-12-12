/** Subscribe to bulk alt-text job progress via realtime with catch-up on stream open. */

import { useRealtime } from '@simple-module-py/realtime';
import { useEffect, useRef } from 'react';

export const BULK_ALT_TEXT_CHANNEL = 'pagebuilder.bulk_alt_text';

const EMPTY_ONLY: string[] = [];

/**
 * Follow ``pagebuilder.bulk_alt_text:<jobId>`` while a bulk job is active.
 * Returns ``true`` when the SSE stream is open; fires ``onUpdate`` on each
 * server event and once when the stream transitions to ``open`` so fast jobs
 * that completed while connecting are never missed.
 */
export function useBulkAltTextRealtime(jobId: string | null, onUpdate: () => void): boolean {
  const callbackRef = useRef(onUpdate);
  callbackRef.current = onUpdate;

  const { status } = useRealtime({
    channel: jobId ? BULK_ALT_TEXT_CHANNEL : '',
    key: jobId ?? undefined,
    only: EMPTY_ONLY,
    onEvent: () => {
      if (jobId) callbackRef.current();
    },
  });

  const isOpen = Boolean(jobId) && status === 'open';
  const wasOpen = useRef(false);
  const lastJobId = useRef<string | null>(null);

  useEffect(() => {
    if (!jobId) {
      wasOpen.current = false;
      lastJobId.current = null;
      return;
    }
    const jobChanged = lastJobId.current !== jobId;
    lastJobId.current = jobId;
    if (isOpen && (!wasOpen.current || jobChanged)) {
      callbackRef.current();
    }
    wasOpen.current = isOpen;
  }, [jobId, isOpen]);

  return isOpen;
}
