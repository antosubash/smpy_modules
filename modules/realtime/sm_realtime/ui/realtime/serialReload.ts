/**
 * Inertia runs `router.reload` as an async visit, and async visits are never
 * cancelled, so two overlapping reloads can land out of order and leave older
 * props on screen. Run one reload at a time and fold every request that
 * arrives meanwhile into a single follow-up.
 */
export function createSerialReload(
  reload: (only: string[], onFinish: () => void) => void,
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
    reload(only, () => {
      inFlight = false;
      const next = queued;
      queued = undefined;
      if (next?.size) run([...next]);
    });
  };
  return run;
}
