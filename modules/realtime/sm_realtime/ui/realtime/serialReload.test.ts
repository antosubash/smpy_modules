import { describe, expect, it } from 'vitest';
import { createSerialReload, type ReloadHandlers } from './serialReload';

type Call = { only: string[]; handlers: ReloadHandlers };

function setup(start = true) {
  const calls: Call[] = [];
  const reload = createSerialReload((only, handlers) => {
    calls.push({ only, handlers });
    if (start) handlers.onCancelToken();
  });
  return { calls, reload };
}

describe('createSerialReload', () => {
  it('runs one reload at a time and merges requests made meanwhile', () => {
    const { calls, reload } = setup();
    reload(['a']);
    reload(['b']);
    reload(['a', 'c']);
    expect(calls.map((c) => c.only)).toEqual([['a']]);

    calls[0].handlers.onFinish();
    expect(calls.map((c) => c.only)).toEqual([['a'], ['b', 'a', 'c']]);

    calls[1].handlers.onFinish();
    reload(['d']);
    expect(calls.map((c) => c.only)).toEqual([['a'], ['b', 'a', 'c'], ['d']]);
  });

  it('frees the slot when a before listener vetoes the visit', () => {
    const { calls, reload } = setup(false);
    reload(['a']);
    reload(['b']);
    expect(calls.map((c) => c.only)).toEqual([['a'], ['b']]);
  });

  it('drops queued props when navigation cancels the reload', () => {
    const { calls, reload } = setup();
    reload(['a']);
    reload(['b']);
    calls[0].handlers.onCancel();
    calls[0].handlers.onFinish();
    expect(calls).toHaveLength(1);
    reload(['c']);
    expect(calls.map((c) => c.only)).toEqual([['a'], ['c']]);
  });
});
