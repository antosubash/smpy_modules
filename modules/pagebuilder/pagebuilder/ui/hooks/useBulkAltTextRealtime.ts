/** Subscribe to bulk alt-text job progress via realtime with catch-up on stream open. */

import { useRealtime } from '@simple-module-py/realtime';
import { useEffect, useRef } from 'react';

export const BULK_ALT_TEXT_CHANNEL = 'pagebuilder.bulk_alt_text';
/** Slow safety-net reconciliation interval while an SSE stream is open. */
export const REALTIME_RECONCILE_MS = 15_000;

const EMPTY_ONLY: string[] = [];

/**
 * Follow ``pagebuilder.bulk_alt_text:<jobId>`` while a bulk job is active.
 * Returns ``true`` when the SSE stream is open; fires ``onUpdate`` on each
 * server event and once when the stream opens for a job.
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
  const lastOpenJobId = useRef<string | null>(null);

  useEffect(() => {
    if (!isOpen || !jobId) {
      lastOpenJobId.current = null;
      return;
    }
    if (lastOpenJobId.current !== jobId) {
      lastOpenJobId.current = jobId;
      callbackRef.current();
    }
  }, [jobId, isOpen]);

  return isOpen;
}
