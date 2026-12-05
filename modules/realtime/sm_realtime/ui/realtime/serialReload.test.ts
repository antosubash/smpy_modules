import { afterEach, describe, expect, it, vi } from 'vitest';
import { createSerialReload, RELOAD_LIFETIME_MS, type ReloadHandlers } from './serialReload';

type Call = { only: string[]; handlers: ReloadHandlers };

function setup(start = true) {
  const calls: Call[] = [];
  const cancels: string[][] = [];
  const page = { path: '/records' };
  const serial = createSerialReload(
    (only, handlers) => {
      calls.push({ only, handlers });
      // Inertia fires its global `before` event for our own reload too.
      serial.visitStarting({});
      if (start) {
        handlers.onCancelToken({
          cancel: () => {
            cancels.push(only);
            // Cancelling fires onCancel, onFinish and the global finish event.
            handlers.onCancel();
            handlers.onFinish();
            serial.visitFinished();
          },
        });
      }
    },
    () => page.path,
  );
  return { calls, cancels, page, ...serial };
}

const onlys = (calls: Call[]) => calls.map((c) => c.only);

afterEach(() => {
  vi.useRealTimers();
});

describe('createSerialReload', () => {
  it('runs one reload at a time and merges requests made meanwhile', () => {
    const { calls, reload } = setup();
    reload(['a']);
    reload(['b']);
    reload(['a', 'c']);
    expect(onlys(calls)).toEqual([['a']]);

    calls[0].handlers.onFinish();
    expect(onlys(calls)).toEqual([['a'], ['b', 'a', 'c']]);

    calls[1].handlers.onFinish();
    reload(['d']);
    expect(onlys(calls)).toEqual([['a'], ['b', 'a', 'c'], ['d']]);
  });

  it('frees the slot when a before listener vetoes the visit', () => {
    const { calls, reload } = setup(false);
    reload(['a']);
    reload(['b']);
    expect(onlys(calls)).toEqual([['a'], ['b']]);
  });

  it('steps aside for a same-page visit and reloads after it finishes', () => {
    const { calls, cancels, reload, visitStarting, visitFinished } = setup();
    reload(['a']);
    reload(['b']);
    visitStarting({}); // a filter change on the same page
    expect(cancels).toEqual([['a']]);
    reload(['c']); // arrives while the filter visit is in flight
    expect(onlys(calls)).toEqual([['a']]);
    visitFinished();
    expect(onlys(calls)).toEqual([['a'], ['a', 'b', 'c']]);
  });

  it('drops set-aside props when the visit leaves the page', () => {
    const { calls, page, reload, visitStarting, visitFinished } = setup();
    reload(['a']);
    visitStarting({});
    page.path = '/elsewhere';
    visitFinished();
    expect(onlys(calls)).toEqual([['a']]);
    reload(['d']);
    expect(onlys(calls)).toEqual([['a'], ['d']]);
  });

  it('ignores prefetches and visits while nothing is pending', () => {
    const { cancels, reload, visitStarting } = setup();
    visitStarting({});
    reload(['a']);
    visitStarting({ prefetch: true });
    expect(cancels).toEqual([]);
  });

  it('frees the slot of a visit that never finishes and replays queued props', () => {
    vi.useFakeTimers();
    const calls: Call[] = [];
    const serial = createSerialReload(
      (only, handlers) => {
        calls.push({ only, handlers });
        handlers.onCancelToken({ cancel: () => {} }); // a stalled visit ignores cancel
      },
      () => '/records',
    );
    serial.reload(['a']);
    serial.reload(['b']);
    vi.advanceTimersByTime(RELOAD_LIFETIME_MS - 1);
    expect(calls).toHaveLength(1);
    vi.advanceTimersByTime(1);
    expect(onlys(calls)).toEqual([['a'], ['b']]);
    calls[0].handlers.onFinish(); // a late finish from the abandoned visit
    serial.reload(['c']);
    expect(calls).toHaveLength(2);
  });

  it('replays set-aside props even if the other visit never finishes', () => {
    vi.useFakeTimers();
    const { calls, reload, visitStarting } = setup();
    reload(['a']);
    visitStarting({}); // vetoed by another listener: no finish event
    vi.advanceTimersByTime(RELOAD_LIFETIME_MS);
    expect(onlys(calls)).toEqual([['a'], ['a']]);
  });
});
