/** Subscribe to article translation job progress via realtime with catch-up on open. */

import { useRealtime } from '@simple-module-py/realtime';
import { useEffect, useRef } from 'react';

export const NEWS_TRANSLATION_CHANNEL = 'news.translation_job';

const EMPTY_ONLY: string[] = [];

/**
 * Follow ``news.translation_job:<jobId>`` while a translation job is active.
 * Returns ``true`` when the SSE stream is open; fires ``onUpdate`` on each
 * server event and once when the stream transitions to ``open``.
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
  const wasOpen = useRef(false);
  const lastJobId = useRef<number | null>(null);

  useEffect(() => {
    if (jobId === null) {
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
