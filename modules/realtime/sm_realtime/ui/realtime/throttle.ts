export function createThrottle(
  ms: number,
  flush: (only: string[]) => void,
  isHidden: () => boolean,
) {
  const pending = new Set<string>();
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
    queue(only: string[]) {
      for (const prop of only) pending.add(prop);
      if (timer === undefined) flushPending();
    },
    dispose() {
      ownerDocument?.removeEventListener('visibilitychange', onVisibilityChange);
      clearTimeout(timer);
      timer = undefined;
      pending.clear();
    },
  };
}
