export type ReloadHandlers = {
  onCancelToken: (token: { cancel: () => void }) => void;
  onCancel: () => void;
  onFinish: () => void;
};

// Inertia can drop a visit without calling onFinish (a rejected request
// interceptor, for one), so no reload may hold the queue longer than this.
export const RELOAD_LIFETIME_MS = 30_000;

/** The fields of an Inertia visit the serializer reads. */
export type VisitInfo = { id?: string; prefetch?: boolean };

export type SerialReload = {
  reload: (only: string[]) => void;
  /** Another Inertia visit is starting (the global `before` event). */
  visitStarting: (visit: VisitInfo) => void;
  /** An Inertia visit finished (the global `finish` event). */
  visitFinished: (visit: VisitInfo) => void;
};

/**
 * Inertia runs `router.reload` as an async visit, and async visits are never
 * cancelled by newer ones, so overlapping reloads can land out of order and
 * leave older props on screen. Run one realtime reload at a time, fold every
 * request that arrives meanwhile into a single follow-up, and step aside for
 * any other visit: its props are requested later, so they must land last.
 */
export function createSerialReload(
  reload: (only: string[], handlers: ReloadHandlers) => void,
  currentPath: () => string,
): SerialReload {
  let inFlight = false;
  // True while our own reload starts, or while we cancel it: Inertia fires
  // its global events for our visit too, and those must not count.
  let ownEvent = false;
  let queued: Set<string> | undefined;
  // Props set aside for after another visit finishes.
  let deferred: Set<string> | undefined;
  let deferredTimer: ReturnType<typeof setTimeout> | undefined;
  let deferredPath: string | undefined;
  // IDs of the visits the deferred props wait for. An interrupted visit
  // finishes after its replacement starts, so wait for every one of them.
  const blocking = new Set<string | undefined>();
  let active: { only: string[]; cancel: () => void } | undefined;

  const add = (target: Set<string> | undefined, props: Iterable<string>) => {
    const set = target ?? new Set<string>();
    for (const prop of props) set.add(prop);
    return set;
  };

  const flushDeferred = () => {
    clearTimeout(deferredTimer);
    const props = deferred;
    const path = deferredPath;
    deferred = undefined;
    deferredPath = undefined;
    blocking.clear();
    // After a move to another page its own subscriptions take over.
    if (props?.size && path === currentPath()) run([...props]);
  };

  const run = (only: string[]) => {
    if (deferred) {
      deferred = add(deferred, only);
      return;
    }
    if (inFlight) {
      queued = add(queued, only);
      return;
    }
    inFlight = true;
    let started = false;
    let cancelled = false;
    let timedOut = false;
    let finished = false;
    let cancelVisit: (() => void) | undefined;
    let deadline: ReturnType<typeof setTimeout> | undefined;
    const finish = () => {
      if (finished) return;
      finished = true;
      clearTimeout(deadline);
      active = undefined;
      inFlight = false;
      const next = queued;
      queued = undefined;
      // A cancelled reload means the page is being left: its queued props
      // belong to that page, and replaying them would reload the old URL.
      if (!cancelled && next?.size) run([...next]);
    };
    ownEvent = true;
    try {
      reload(only, {
        // Inertia hands out the cancel token synchronously when the request starts.
        onCancelToken: (token) => {
          started = true;
          cancelVisit = token.cancel;
        },
        onCancel: () => {
          // The deadline's own cancel keeps the queue: it belongs to this page.
          if (!timedOut) cancelled = true;
        },
        onFinish: finish,
      });
    } finally {
      ownEvent = false;
    }
    if (finished) return;
    if (!started) {
      // A `before` listener vetoed the visit; Inertia never calls back.
      finished = true;
      inFlight = false;
      return;
    }
    active = {
      only,
      cancel: () => {
        cancelled = true;
        cancelVisit?.();
        finish();
      },
    };
    deadline = setTimeout(() => {
      // Inertia runs onCancel and onFinish synchronously inside cancel; a
      // stalled visit may not reach them at all. Either way the queued props
      // still belong to the current page, so replay them.
      timedOut = true;
      ownEvent = true;
      try {
        cancelVisit?.();
      } finally {
        ownEvent = false;
      }
      finish();
    }, RELOAD_LIFETIME_MS);
  };

  return {
    reload: run,
    visitStarting: (visit) => {
      if (ownEvent || visit.prefetch) return;
      if (!deferred && !active && !queued) return;
      blocking.add(visit.id);
      deferredPath ??= currentPath();
      deferred = add(add(deferred, active?.only ?? []), queued ?? []);
      queued = undefined;
      ownEvent = true;
      try {
        active?.cancel();
      } finally {
        ownEvent = false;
      }
      // The other visit may be vetoed or dropped and never finish.
      clearTimeout(deferredTimer);
      deferredTimer = setTimeout(flushDeferred, RELOAD_LIFETIME_MS);
    },
    visitFinished: (visit) => {
      if (ownEvent || !deferred || !blocking.delete(visit.id)) return;
      if (blocking.size === 0) flushDeferred();
    },
  };
}
