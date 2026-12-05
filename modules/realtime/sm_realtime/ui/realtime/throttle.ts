export function createThrottle<T>(
  ms: number,
  flush: (items: T[]) => void,
  isHidden: () => boolean,
) {
  const pending = new Set<T>();
  const ownerDocument = globalThis.document;
  let timer: ReturnType<typeof setTimeout> | undefined;

  function flushPending() {
    if (!pending.size || isHidden()) return;
    const only = [...pending];
    pending.clear();
    timer = setTimeout(() => {
      timer = undefined;
      flushPending();
    }, ms);
    flush(only);
  }

  function onVisibilityChange() {
    if (isHidden() || !pending.size) return;
    clearTimeout(timer);
    timer = undefined;
    flushPending();
  }

  ownerDocument?.addEventListener('visibilitychange', onVisibilityChange);
  return {
    queue(only: T[]) {
      for (const prop of only) pending.add(prop);
      if (timer === undefined) flushPending();
    },
    discard(item: T) {
      pending.delete(item);
    },
    dispose() {
      ownerDocument?.removeEventListener('visibilitychange', onVisibilityChange);
      clearTimeout(timer);
      timer = undefined;
      pending.clear();
    },
  };
}
