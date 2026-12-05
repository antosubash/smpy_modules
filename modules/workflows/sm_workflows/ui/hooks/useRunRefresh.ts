/** Reload a run's props (and the per-wait `can`) while the run moves on its own. */

import { router } from '@inertiajs/react';
import { useEffect, useRef } from 'react';

import type { RunDetail, StepRow, WaitRow } from '../utils/types';

export const REFRESH_MS = 2000;
/** A due sleep ends when the sweep (every 30 s) wakes it, so it is checked less often. */
export const SLEEP_REFRESH_MS = 5000;
/** Only a sleep that ends within this window is followed; a longer one needs a reload. */
export const SLEEP_FOLLOW_MS = 10 * 60_000;
const PROPS = ['run', 'steps', 'waits', 'can'];

/** Milliseconds until a sleeping run's `wake_at` (negative once due); null when not sleeping. */
function untilWake(run: RunDetail, now: number): number | null {
  if (run.status !== 'sleeping' || !run.wake_at) return null;
  const left = Date.parse(run.wake_at) - now;
  return Number.isFinite(left) ? left : null;
}

/**
 * A run is moving while it is `pending` or `running`, while it sleeps until a
 * `wake_at` at most {@link SLEEP_FOLLOW_MS} away, or while it waits with an
 * answer delivered to a wait step that has not taken it yet. The advance runs
 * on a worker (or on a background thread in eager mode), never inside the
 * request that started it. A stuck run is not moving: nothing will change on
 * its own.
 */
export function isMoving(
  run: RunDetail,
  steps: StepRow[],
  waits: WaitRow[],
  now = Date.now(),
): boolean {
  if (run.stuck) return false;
  if (run.status === 'pending' || run.status === 'running') return true;
  if (run.status === 'sleeping') {
    const left = untilWake(run, now);
    return left !== null && left <= SLEEP_FOLLOW_MS;
  }
  if (run.status !== 'waiting') return false;
  const open = new Set(steps.filter((s) => s.status === 'waiting').map((s) => s.name));
  return waits.some((wait) => wait.consumed_at !== null && open.has(wait.name));
}

/** The wait before the next reload: a sleeping run is next checked once it is due. */
export function nextDelay(run: RunDetail, now = Date.now()): number {
  const left = untilWake(run, now);
  return left === null ? REFRESH_MS : Math.max(SLEEP_REFRESH_MS, left);
}

/** One reload at a time: the next is scheduled when the last finishes; a hidden tab skips. */
export function useRunRefresh(run: RunDetail, steps: StepRow[], waits: WaitRow[]): void {
  const moving = isMoving(run, steps, waits);
  const { status, wake_at: wakeAt } = run;
  // The effect outlives renders while the run keeps moving; read the newest props.
  const latest = useRef(run);
  latest.current = run;
  // biome-ignore lint/correctness/useExhaustiveDependencies: a changed status or wake_at must re-time the pending timer (a sleep's long delay would outlast a replay that makes the run pending)
  useEffect(() => {
    if (!moving) return;
    let stopped = false;
    let timer: number | undefined;
    const schedule = () => {
      if (!stopped) timer = window.setTimeout(tick, nextDelay(latest.current));
    };
    function tick() {
      if (document.hidden) return schedule();
      router.reload({ only: PROPS, onFinish: schedule });
    }
    schedule();
    return () => {
      stopped = true;
      window.clearTimeout(timer);
    };
  }, [moving, status, wakeAt]);
}
