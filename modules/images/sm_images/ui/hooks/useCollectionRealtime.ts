/** Subscribe to an image collection's realtime processing channel with catch-up on open. */

import { useRealtime } from '@simple-module-py/realtime';
import { useEffect, useRef } from 'react';

export const IMAGES_COLLECTION_CHANNEL = 'images.collection';
export const IMAGES_COLLECTION_JOBS_CHANNEL = 'images.collection_jobs';
export const IMAGES_EVENT_PIPELINE = 'pipeline';
export const IMAGES_EVENT_REGROUP = 'regroup';
export const IMAGES_EVENT_IMPORT = 'import';
export const IMAGES_EVENT_PROMPT = 'prompt';
/** Slow safety-net reconciliation interval while an SSE stream is open. */
export const REALTIME_RECONCILE_MS = 15_000;

const EMPTY_ONLY: string[] = [];

/**
 * Follow an images collection realtime channel while ``active`` and filter by
 * ``events``. Defaults to ``images.collection_jobs`` (edit-gated); gallery
 * screens pass ``images.collection`` (view-gated). Returns ``true`` when the
 * SSE stream is open; fires ``onUpdate`` on matching server events and once
 * when the stream opens for a subscription key.
 */
export function useCollectionRealtime(
  collectionId: string | null | undefined,
  active: boolean,
  events: readonly string[],
  onUpdate: () => void,
  channel: string = IMAGES_COLLECTION_JOBS_CHANNEL,
): boolean {
  const callbackRef = useRef(onUpdate);
  callbackRef.current = onUpdate;
  const eventsRef = useRef(events);
  eventsRef.current = events;

  const key = active && collectionId ? collectionId : undefined;
  const { status } = useRealtime({
    channel: key ? channel : '',
    key,
    only: EMPTY_ONLY,
    onEvent: (ev) => {
      if (!key) return;
      const wanted = eventsRef.current;
      if (wanted.length === 0 || wanted.includes(ev.event)) {
        callbackRef.current();
      }
    },
  });

  const isOpen = Boolean(key) && status === 'open';
  const lastOpenKey = useRef<string | null>(null);

  useEffect(() => {
    const token = key ? `${channel}:${key}` : null;
    if (!isOpen || !token) {
      lastOpenKey.current = null;
      return;
    }
    if (lastOpenKey.current !== token) {
      lastOpenKey.current = token;
      callbackRef.current();
    }
  }, [channel, key, isOpen]);

  return isOpen;
}
