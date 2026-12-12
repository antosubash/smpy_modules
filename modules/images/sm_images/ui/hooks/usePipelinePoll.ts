import { type MutableRefObject, useCallback, useEffect, useRef } from 'react';

import { getPipeline } from '../utils/api';
import type { PipelineOverview } from '../utils/types';
import {
  IMAGES_EVENT_PIPELINE,
  IMAGES_EVENT_PROMPT,
  REALTIME_RECONCILE_MS,
  useCollectionRealtime,
} from './useCollectionRealtime';

/** How often the pipeline's counts are read again while runs are in flight. */
export const PIPELINE_POLL_MS = 3000;
const PIPELINE_EVENTS = [IMAGES_EVENT_PIPELINE, IMAGES_EVENT_PROMPT] as const;

/** Whether any run of the collection is still pending or running. */
export function hasActiveRuns(overview: PipelineOverview | null): boolean {
  if (!overview) return false;
  if (overview.pending > 0) return true;
  return Object.values(overview.status).some((c) => (c.pending ?? 0) + (c.running ?? 0) > 0);
}

/**
 * Re-read the pipeline overview every {@link PIPELINE_POLL_MS} while `active`
 * (runs in flight, or a restart request outstanding), and hand each read to
 * `onRead`. Stops as soon as `active` turns false; one read at a time; the
 * request in flight is aborted on unmount. A failed read is skipped: the next
 * tick tries again. `epoch` (optional) is bumped by the caller whenever its own
 * write (a save, a restart) changes what the server holds: a read that began
 * under an older epoch is dropped, so it cannot put the older state back.
 */
export function usePipelinePoll(
  collectionId: string,
  active: boolean,
  onRead: (next: PipelineOverview) => void,
  epoch?: MutableRefObject<number>,
): void {
  const handler = useRef(onRead);
  handler.current = onRead;
  const activeRef = useRef(active);
  activeRef.current = active;
  const controllerRef = useRef<AbortController | null>(null);
  const pendingRef = useRef(false);

  const readOnce = useCallback(() => {
    if (!activeRef.current) return;
    if (controllerRef.current !== null) {
      // Coalesce concurrent notifications into one trailing read so a final
      // event arriving during an in-flight GET is never dropped.
      pendingRef.current = true;
      return;
    }
    const controller = new AbortController();
    controllerRef.current = controller;
    pendingRef.current = false;
    const began = epoch?.current;
    getPipeline(collectionId, controller.signal)
      .then((next) => {
        if (!controller.signal.aborted && epoch?.current === began) handler.current(next);
      })
      .catch(() => {})
      .finally(() => {
        if (controllerRef.current !== controller) return;
        controllerRef.current = null;
        if (pendingRef.current && activeRef.current) {
          pendingRef.current = false;
          readOnce();
        }
      });
  }, [collectionId, epoch]);

  const isRealtimeOpen = useCollectionRealtime(collectionId, active, PIPELINE_EVENTS, readOnce);

  useEffect(() => {
    if (!active) return;
    const delay = isRealtimeOpen ? REALTIME_RECONCILE_MS : PIPELINE_POLL_MS;
    const timer = setInterval(readOnce, delay);
    return () => {
      clearInterval(timer);
      pendingRef.current = false;
      controllerRef.current?.abort();
      controllerRef.current = null;
    };
  }, [active, isRealtimeOpen, readOnce]);
}
