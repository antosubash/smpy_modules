import { useCallback, useEffect, useRef, useState } from 'react';

import { listImages } from '../utils/api';
import type { GalleryFilter, ImageItem } from '../utils/types';
import {
  IMAGES_COLLECTION_CHANNEL,
  IMAGES_EVENT_PIPELINE,
  REALTIME_RECONCILE_MS,
  useCollectionRealtime,
} from './useCollectionRealtime';
import { type CursorList, useCursorList } from './useCursorList';

const GALLERY_EVENTS = [IMAGES_EVENT_PIPELINE] as const;

export type Gallery = CursorList<ImageItem> & {
  filter: GalleryFilter;
  setFilter: (filter: GalleryFilter) => void;
};

/** How often, and how many times, a gallery re-reads while previews are still
 *  being made. Bounded so a failed pipeline does not poll forever. */
export const POLL_MS = 3000;
export const POLL_LIMIT = 20;

/** A collection's gallery: filter chips, cursor paging, and a short re-read
 *  while any shown image is still waiting for its `small` rendition. */
export function useImages(collectionId: string): Gallery {
  const [filter, setFilter] = useState<GalleryFilter>('all');
  const list = useCursorList(`${collectionId}:${filter}`, (cursor) =>
    listImages(collectionId, filter, cursor),
  );
  const waiting = list.items.some((image) => image.thumb_url === null);
  const [polls, setPolls] = useState(0);
  const { reload } = list;
  const inFlightRef = useRef(false);
  const pendingRef = useRef(false);
  const coalesceEpochRef = useRef(0);
  // biome-ignore lint/correctness/useExhaustiveDependencies: reset coalescing state when collection or filter changes
  useEffect(() => {
    const epoch = ++coalesceEpochRef.current;
    inFlightRef.current = false;
    pendingRef.current = false;
    return () => {
      if (coalesceEpochRef.current === epoch) {
        coalesceEpochRef.current += 1;
        inFlightRef.current = false;
        pendingRef.current = false;
      }
    };
  }, [collectionId, filter]);

  // Coalesce high-volume pipeline events into one in-flight read + one trailing
  // refresh so rapid events never continuously supersede `useCursorList`.
  const coalescedReload = useCallback(() => {
    const epoch = coalesceEpochRef.current;
    if (inFlightRef.current) {
      pendingRef.current = true;
      return;
    }
    inFlightRef.current = true;
    pendingRef.current = false;
    void reload().finally(() => {
      if (coalesceEpochRef.current !== epoch) return;
      inFlightRef.current = false;
      if (pendingRef.current) {
        pendingRef.current = false;
        coalescedReload();
      }
    });
  }, [reload]);

  const isRealtimeOpen = useCollectionRealtime(
    collectionId,
    waiting,
    GALLERY_EVENTS,
    coalescedReload,
    IMAGES_COLLECTION_CHANNEL,
  );

  useEffect(() => {
    if (!waiting || polls >= POLL_LIMIT) return;
    const delay = isRealtimeOpen ? REALTIME_RECONCILE_MS : POLL_MS;
    const timer = window.setTimeout(() => {
      setPolls((n) => n + 1);
      coalescedReload();
    }, delay);
    return () => window.clearTimeout(timer);
  }, [waiting, isRealtimeOpen, polls, coalescedReload]);

  // A new filter or an upload that brings new pending images starts a fresh budget.
  // biome-ignore lint/correctness/useExhaustiveDependencies: reset on filter change
  useEffect(() => setPolls(0), [collectionId, filter]);

  const restart = async () => {
    setPolls(0);
    await list.reload();
  };

  return { ...list, filter, setFilter, reload: restart };
}
