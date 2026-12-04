import { describe, expect, it } from 'vitest';
import { createSerialReload } from './serialReload';

describe('createSerialReload', () => {
  it('runs one reload at a time and merges requests made meanwhile', () => {
    const calls: { only: string[]; finish: () => void }[] = [];
    const reload = createSerialReload((only, finish) => calls.push({ only, finish }));

    reload(['a']);
    reload(['b']);
    reload(['a', 'c']);
    expect(calls.map((c) => c.only)).toEqual([['a']]);

    calls[0].finish();
    expect(calls.map((c) => c.only)).toEqual([['a'], ['b', 'a', 'c']]);

    calls[1].finish();
    expect(calls).toHaveLength(2);
    reload(['d']);
    expect(calls[2].only).toEqual(['d']);
  });
});
