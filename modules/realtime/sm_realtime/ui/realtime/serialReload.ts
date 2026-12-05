export type ReloadHandlers = {
  onCancelToken: () => void;
  onCancel: () => void;
  onFinish: () => void;
};

/**
 * Inertia runs `router.reload` as an async visit, and async visits are never
 * cancelled by newer ones, so two overlapping reloads can land out of order
 * and leave older props on screen. Run one reload at a time and fold every
 * request that arrives meanwhile into a single follow-up.
 */
export function createSerialReload(
  reload: (only: string[], handlers: ReloadHandlers) => void,
): (only: string[]) => void {
  let inFlight = false;
  let queued: Set<string> | undefined;
  const run = (only: string[]) => {
    if (inFlight) {
      queued ??= new Set();
      for (const prop of only) queued.add(prop);
      return;
    }
    inFlight = true;
    let started = false;
    let cancelled = false;
    reload(only, {
      // Inertia hands out the cancel token synchronously when the request starts.
      onCancelToken: () => {
        started = true;
      },
      onCancel: () => {
        cancelled = true;
      },
      onFinish: () => {
        inFlight = false;
        const next = queued;
        queued = undefined;
        // A cancelled reload means the page is being left: its queued props
        // belong to that page, and replaying them would reload the old URL.
        if (!cancelled && next?.size) run([...next]);
      },
    });
    // A `before` listener can veto the visit; Inertia then never calls back.
    if (!started) inFlight = false;
  };
  return run;
}
