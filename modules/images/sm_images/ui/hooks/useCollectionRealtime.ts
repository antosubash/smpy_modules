/** Subscribe to an image collection's realtime processing channel with catch-up on open. */

import { useRealtime } from '@simple-module-py/realtime';
import { useEffect, useRef } from 'react';

export const IMAGES_COLLECTION_CHANNEL = 'images.collection';
export const IMAGES_EVENT_PIPELINE = 'pipeline';
export const IMAGES_EVENT_REGROUP = 'regroup';
export const IMAGES_EVENT_IMPORT = 'import';
export const IMAGES_EVENT_PROMPT = 'prompt';

const EMPTY_ONLY: string[] = [];

/**
 * Follow ``images.collection:<collectionId>`` while ``active`` and filter by
 * ``events``. Returns ``true`` when the SSE stream is open; fires ``onUpdate``
 * on matching server events and once when the stream transitions to ``open``.
 */
export function useCollectionRealtime(
  collectionId: string | null | undefined,
  active: boolean,
  events: readonly string[],
  onUpdate: () => void,
): boolean {
  const callbackRef = useRef(onUpdate);
  callbackRef.current = onUpdate;
  const eventsRef = useRef(events);
  eventsRef.current = events;

  const key = active && collectionId ? collectionId : undefined;
  const { status } = useRealtime({
    channel: key ? IMAGES_COLLECTION_CHANNEL : '',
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
  const wasOpen = useRef(false);
  const lastKey = useRef<string | undefined>(undefined);

  useEffect(() => {
    if (!key) {
      wasOpen.current = false;
      lastKey.current = undefined;
      return;
    }
    const keyChanged = lastKey.current !== key;
    lastKey.current = key;
    if (isOpen && (!wasOpen.current || keyChanged)) {
      callbackRef.current();
    }
    wasOpen.current = isOpen;
  }, [key, isOpen]);

  return isOpen;
}
