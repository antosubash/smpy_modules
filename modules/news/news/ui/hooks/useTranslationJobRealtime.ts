/** Subscribe to article translation job progress via realtime with catch-up on open. */

import { useRealtime } from '@simple-module-py/realtime';
import { useEffect, useRef } from 'react';

export const NEWS_TRANSLATION_CHANNEL = 'news.translation_job';
/** Slow safety-net reconciliation interval while an SSE stream is open. */
export const REALTIME_RECONCILE_MS = 15_000;

const EMPTY_ONLY: string[] = [];

/**
 * Follow ``news.translation_job:<jobId>`` while a translation job is active.
 * Returns ``true`` when the SSE stream is open; fires ``onUpdate`` on each
 * server event and once when the stream opens for a job.
 */
export function useTranslationJobRealtime(jobId: number | null, onUpdate: () => void): boolean {
  const callbackRef = useRef(onUpdate);
  callbackRef.current = onUpdate;

  const { status } = useRealtime({
    channel: jobId !== null ? NEWS_TRANSLATION_CHANNEL : '',
    key: jobId !== null ? String(jobId) : undefined,
    only: EMPTY_ONLY,
    onEvent: () => {
      if (jobId !== null) callbackRef.current();
    },
  });

  const isOpen = jobId !== null && status === 'open';
  const lastOpenJobId = useRef<number | null>(null);

  useEffect(() => {
    if (!isOpen || jobId === null) {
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
