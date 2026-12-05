/** Reload a run's props (and the per-wait `can`) while the run moves on its own. */

import { router } from '@inertiajs/react';
import { useEffect, useRef } from 'react';

import type { RunDetail, StepRow, WaitRow } from '../utils/types';

export const REFRESH_MS = 2000;
/** A run waiting for a person changes whenever someone answers, maybe in another tab or by mail. */
export const WAIT_REFRESH_MS = 15_000;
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
 * `wake_at` at most {@link SLEEP_FOLLOW_MS} away, or while it is `waiting` (a
 * person may answer at any moment; see {@link nextDelay} for how often). The advance runs
 * on a worker (or on a background thread in eager mode), never inside the
 * request that started it. A stuck run is not moving: nothing will change on
 * its own.
 */
export function isMoving(
  run: RunDetail,
  _steps: StepRow[],
  _waits: WaitRow[],
  now = Date.now(),
): boolean {
  if (run.stuck) return false;
  if (run.status === 'pending' || run.status === 'running') return true;
  if (run.status === 'sleeping') {
    const left = untilWake(run, now);
    return left !== null && left <= SLEEP_FOLLOW_MS;
  }
  return run.status === 'waiting';
}

/** A delivered answer that its wait step has not taken yet: the run is about to move. */
export function answerAwaitsStep(steps: StepRow[], waits: WaitRow[]): boolean {
  const open = new Set(steps.filter((s) => s.status === 'waiting').map((s) => s.name));
  return waits.some((wait) => wait.consumed_at !== null && open.has(wait.name));
}

/**
 * The wait before the next reload: a sleeping run is next checked once it is due, a
 * waiting run every {@link WAIT_REFRESH_MS} (fast while a delivered answer is taken up).
 */
export function nextDelay(
  run: RunDetail,
  steps: StepRow[],
  waits: WaitRow[],
  now = Date.now(),
): number {
  if (run.status === 'waiting') {
    return answerAwaitsStep(steps, waits) ? REFRESH_MS : WAIT_REFRESH_MS;
  }
  const left = untilWake(run, now);
  return left === null ? REFRESH_MS : Math.max(SLEEP_REFRESH_MS, left);
}

/** One reload at a time: the next is scheduled when the last finishes; a hidden tab skips. */
export function useRunRefresh(run: RunDetail, steps: StepRow[], waits: WaitRow[]): void {
  const moving = isMoving(run, steps, waits);
  const { status, wake_at: wakeAt } = run;
  // The effect outlives renders while the run keeps moving; read the newest props.
  const latest = useRef({ run, steps, waits });
  latest.current = { run, steps, waits };
  const answered = answerAwaitsStep(steps, waits);
  // biome-ignore lint/correctness/useExhaustiveDependencies: a changed status, wake_at or delivered-answer state must re-time the pending timer (a sleep's or wait's long delay would outlast a replay or an answer)
  useEffect(() => {
    if (!moving) return;
    let stopped = false;
    let timer: number | undefined;
    const schedule = () => {
      if (stopped) return;
      const { run, steps, waits } = latest.current;
      timer = window.setTimeout(tick, nextDelay(run, steps, waits));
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
  }, [moving, status, wakeAt, answered]);
}
