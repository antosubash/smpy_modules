/** Reload a run's props (and the per-wait `can`) while the run moves on its own. */

import { router } from '@inertiajs/react';
import { useEffect } from 'react';

import type { RunDetail, StepRow, WaitRow } from '../utils/types';

export const REFRESH_MS = 2000;
const PROPS = ['run', 'steps', 'waits', 'can'];

/**
 * A run is moving while it is `pending` or `running`, or while it waits with an
 * answer delivered to a wait step that has not taken it yet. The advance runs on
 * a worker (or on a background thread in eager mode), never inside the request
 * that started it. A stuck run is not moving: nothing will change on its own.
 */
export function isMoving(run: RunDetail, steps: StepRow[], waits: WaitRow[]): boolean {
  if (run.stuck) return false;
  if (run.status === 'pending' || run.status === 'running') return true;
  if (run.status !== 'waiting') return false;
  const open = new Set(steps.filter((s) => s.status === 'waiting').map((s) => s.name));
  return waits.some((wait) => wait.consumed_at !== null && open.has(wait.name));
}

/** One reload at a time: the next is scheduled when the last finishes; a hidden tab skips. */
export function useRunRefresh(run: RunDetail, steps: StepRow[], waits: WaitRow[]): void {
  const moving = isMoving(run, steps, waits);
  useEffect(() => {
    if (!moving) return;
    let stopped = false;
    let timer: number | undefined;
    const schedule = () => {
      if (!stopped) timer = window.setTimeout(tick, REFRESH_MS);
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
  }, [moving]);
}
