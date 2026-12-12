import { useCallback, useEffect, useRef, useState } from 'react';

import { getRegroup } from '../utils/api-groups';
import { ApiError, errorText } from '../utils/api-net';
import type { RegroupJob } from '../utils/types';
import {
  IMAGES_EVENT_REGROUP,
  REALTIME_RECONCILE_MS,
  useCollectionRealtime,
} from './useCollectionRealtime';

const REGROUP_EVENTS = [IMAGES_EVENT_REGROUP] as const;

export const POLL_MS = 2000;
/** The longest wait between two reads after failures (2 s, 4 s, ... 30 s). */
export const MAX_BACKOFF_MS = 30_000;
/** Consecutive failed reads after which polling stops and says why. */
export const MAX_FAILURES = 10;

export type RegroupPoll = {
  job: RegroupJob | null;
  /** The job no longer exists (404): polling stopped. */
  gone: boolean;
  /** Why polling gave up after `MAX_FAILURES` failed reads in a row. */
  error: string | null;
  /** Immediately apply a known job snapshot (e.g. from cancelRegroup). */
  applyJob: (next: RegroupJob) => void;
};

/** A background regroup's progress: read at once, then every `POLL_MS` while it
 *  runs (or slower safety-net reconciliation while SSE is open). `onFinished`
 *  runs once when polling sees it leave `running` (or find it gone), so the
 *  groups list can refresh. A failed read keeps the last progress shown and
 *  backs off; `MAX_FAILURES` in a row stop it. */
export function useRegroupJob(
  jobId: string | null,
  onFinished?: () => void,
  collectionId?: string | null,
): RegroupPoll {
  const [poll, setPoll] = useState<Omit<RegroupPoll, 'applyJob'>>({
    job: null,
    gone: false,
    error: null,
  });
  const finished = useRef(onFinished);
  finished.current = onFinished;
  const tickRef = useRef<(() => void) | null>(null);
  const applyRef = useRef<((next: RegroupJob) => void) | null>(null);
  const isRealtimeOpenRef = useRef(false);
  const active =
    Boolean(jobId) &&
    !poll.gone &&
    !poll.error &&
    (poll.job === null || poll.job.status === 'running');

  const isRealtimeOpen = useCollectionRealtime(collectionId, active, REGROUP_EVENTS, () => {
    tickRef.current?.();
  });
  isRealtimeOpenRef.current = isRealtimeOpen;

  useEffect(() => {
    setPoll({ job: null, gone: false, error: null });
    tickRef.current = null;
    applyRef.current = null;
    if (!jobId) return;
    let alive = true;
    let timer: number | undefined;
    let failures = 0;
    let inFlight = false;
    let pending = false;
    let settled = false;

    const finishOnce = () => {
      if (settled) return;
      settled = true;
      window.clearTimeout(timer);
      timer = undefined;
      finished.current?.();
    };

    const schedule = (wait: number) => {
      window.clearTimeout(timer);
      if (alive && !settled) {
        timer = window.setTimeout(() => void tick(), wait);
      }
    };

    const tick = async () => {
      if (!alive || settled) return;
      if (inFlight) {
        pending = true;
        return;
      }
      inFlight = true;
      pending = false;
      window.clearTimeout(timer);
      timer = undefined;
      let wait = isRealtimeOpenRef.current ? REALTIME_RECONCILE_MS : POLL_MS;
      try {
        const next = await getRegroup(jobId);
        if (!alive || settled) return;
        failures = 0;
        setPoll((p) => ({ ...p, job: next }));
        if (next.status !== 'running') {
          finishOnce();
          return;
        }
        wait = isRealtimeOpenRef.current ? REALTIME_RECONCILE_MS : POLL_MS;
      } catch (e) {
        if (!alive || settled) return;
        if (e instanceof ApiError && e.status === 404) {
          setPoll((p) => ({ ...p, gone: true }));
          finishOnce();
          return;
        }
        failures += 1;
        if (failures >= MAX_FAILURES) {
          setPoll((p) => ({ ...p, error: errorText(e) }));
          return;
        }
        // Transient fetch errors always retry on backoff even when SSE is open.
        wait = Math.min(POLL_MS * 2 ** (failures - 1), MAX_BACKOFF_MS);
      } finally {
        inFlight = false;
      }
      if (!alive || settled) return;
      if (pending) {
        pending = false;
        void tick();
        return;
      }
      schedule(wait);
    };

    tickRef.current = () => void tick();
    applyRef.current = (next: RegroupJob) => {
      if (!alive || settled || next.id !== jobId) return;
      setPoll((p) => ({ ...p, job: next }));
      if (next.status !== 'running') {
        finishOnce();
      }
    };
    void tick();
    return () => {
      alive = false;
      tickRef.current = null;
      applyRef.current = null;
      window.clearTimeout(timer);
    };
  }, [jobId]);

  const wasRealtimeOpen = useRef(false);
  useEffect(() => {
    if (wasRealtimeOpen.current && !isRealtimeOpen && active) {
      tickRef.current?.();
    }
    wasRealtimeOpen.current = isRealtimeOpen;
  }, [active, isRealtimeOpen]);

  const applyJob = useCallback((next: RegroupJob) => {
    applyRef.current?.(next);
  }, []);

  return { ...poll, applyJob };
}
