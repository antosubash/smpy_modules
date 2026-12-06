import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { EventSourceImpl, FakeEventSource } from './eventSource-test-support';
import { RealtimeManager } from './manager';

const reload = vi.fn();
let manager: RealtimeManager;

function advance(ms: number) {
  vi.advanceTimersByTime(ms);
  return FakeEventSource.latest();
}

beforeEach(() => {
  vi.useFakeTimers();
  FakeEventSource.instances = [];
  reload.mockClear();
  manager = new RealtimeManager({
    url: '/realtime/stream',
    throttleMs: 1000,
    reload,
    EventSourceImpl,
    random: () => 0.5,
  });
});

afterEach(() => {
  manager.dispose();
  vi.useRealTimers();
});

it('subscribes_builds_sorted_url', () => {
  manager.subscribe({ channel: 'z', key: '17', only: ['z'] });
  manager.subscribe({ channel: 'a', only: ['a'] });
  manager.subscribe({ channel: 'a', only: ['other'] });
  expect(advance(250).url).toBe('/realtime/stream?c=a&c=z:17');
  expect(FakeEventSource.instances).toHaveLength(1);
});

it('debounced_reconnect_on_topic_change', () => {
  const unsubscribe = manager.subscribe({ channel: 'a', only: ['a'] });
  const first = advance(250);
  const second = manager.subscribe({ channel: 'b', only: ['b'] });
  advance(249);
  expect(FakeEventSource.instances).toHaveLength(1);
  expect(advance(1).url).toBe('/realtime/stream?c=a&c=b');
  expect(first.readyState).toBe(FakeEventSource.CLOSED);
  unsubscribe();
  second();
  expect(manager.status).toBe('connecting'); // kept briefly for a remount
  expect(advance(1000).readyState).toBe(FakeEventSource.CLOSED);
  expect(manager.status).toBe('closed');
  expect(FakeEventSource.instances).toHaveLength(2);
});

it('invalidate_matches_channel_and_key', () => {
  const wildcard = vi.fn();
  const exact = vi.fn();
  const unrelated = vi.fn();
  manager.subscribe({ channel: 'a', only: ['list'], onEvent: wildcard });
  manager.subscribe({ channel: 'a', key: '1', only: ['item'], onEvent: exact });
  manager.subscribe({ channel: 'a', key: '2', only: ['other'], onEvent: unrelated });
  manager.subscribe({ channel: 'b', key: '1', only: ['different'], onEvent: unrelated });
  const source = advance(250);
  source.emit('hello', { stream: 'first' });
  const event = { channel: 'a', key: '1', event: 'updated', only: ['item'] };
  source.emit('invalidate', event);
  expect(wildcard).toHaveBeenCalledWith(event);
  expect(exact).toHaveBeenCalledWith(event);
  expect(unrelated).not.toHaveBeenCalled();
  expect(reload.mock.calls).toEqual([[['item']]]);
});

it('duplicate topics do not extend a pending reconnect', () => {
  manager.subscribe({ channel: 'a', only: ['a'] });
  const first = advance(250);
  manager.subscribe({ channel: 'b', only: ['b'] });
  advance(249);
  manager.subscribe({ channel: 'b', only: ['other'] });
  expect(advance(1)).not.toBe(first);
});

it('reconnect_hello_reloads_all', () => {
  manager.subscribe({ channel: 'a', only: ['list', 'item'] });
  manager.subscribe({ channel: 'b', only: ['item'] });
  const source = advance(250);
  source.emit('hello', { stream: 'first' });
  expect(reload).not.toHaveBeenCalled();
  source.emit('hello', { stream: 'second' });
  expect(reload.mock.calls).toEqual([[['list', 'item']]]);
  expect(manager.streamId).toBe('second');
});

it('bye_backoff_no_hot_loop', () => {
  manager.subscribe({ channel: 'a', only: ['list'] });
  advance(250).emit('hello', { stream: 'first' });
  for (const delay of [1000, 2000, 4000]) {
    const source = FakeEventSource.latest();
    source.emit('hello', { stream: 'short-lived' });
    source.emit('bye', { reason: 'expired' });
    expect(source.readyState).toBe(FakeEventSource.CLOSED);
    expect(manager.streamId).toBeNull();
    expect(advance(delay - 1)).toBe(source);
    expect(advance(1)).not.toBe(source);
  }
  const source = FakeEventSource.latest();
  source.emit('hello', { stream: 'recovered' });
  advance(30_000);
  source.emit('bye', { reason: 'expired' });
  expect(advance(999)).toBe(source);
  expect(advance(1)).not.toBe(source);
});

it('waits for native reconnect until EventSource is closed', () => {
  manager.subscribe({ channel: 'a', only: ['list'] });
  const source = advance(250);
  source.emit('hello', { stream: 'first' });
  source.onerror?.();
  expect(manager.streamId).toBeNull();
  expect(advance(5000)).toBe(source);
  source.close();
  source.onerror?.();
  expect(advance(999)).toBe(source);
  expect(advance(1)).not.toBe(source);
});

it('resets backoff when a stable connection falls back to native retry', () => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'performance'] });
  manager.subscribe({ channel: 'a', only: ['list'] });
  advance(250).emit('bye');
  const source = advance(1000);
  source.emit('hello', { stream: 'stable' });
  advance(30_000);
  source.onerror?.();
  source.close();
  source.onerror?.();
  expect(advance(999)).toBe(source);
  expect(advance(1)).not.toBe(source);
});

it('reloads subscriber props for resync and invalidations without prop names', () => {
  manager.subscribe({ channel: 'a', only: ['list'] });
  manager.subscribe({ channel: 'b', only: ['item'] });
  const source = advance(250);
  source.emit('hello', { stream: 'first', reconnected: true });
  expect(reload.mock.calls).toEqual([[['list', 'item']]]);
  advance(1000);
  source.emit('invalidate', { channel: 'a', key: null, event: 'updated', only: [] });
  expect(reload).toHaveBeenLastCalledWith(['list']);
  advance(1000);
  source.emit('resync');
  expect(reload).toHaveBeenLastCalledWith(['list', 'item']);
});

it('drops queued props for subscriptions that end before the trailing reload', () => {
  const unsubscribe = manager.subscribe({ channel: 'a', only: ['oldPage'] });
  manager.subscribe({ channel: 'b', only: ['currentPage'] });
  const source = advance(250);
  source.emit('hello', { stream: 'first' });
  source.emit('invalidate', { channel: 'b', key: null, event: 'updated', only: [] });
  source.emit('invalidate', { channel: 'a', key: null, event: 'updated', only: ['explicit'] });
  source.emit('invalidate', { channel: 'b', key: null, event: 'updated', only: [] });
  unsubscribe();
  advance(1000);
  expect(reload.mock.calls).toEqual([[['currentPage']], [['currentPage']]]);
});

it('resets backoff when a topic change replaces a stable stream', () => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'performance'] });
  manager.subscribe({ channel: 'a', only: ['list'] });
  advance(250).emit('bye');
  const stable = advance(1000);
  stable.emit('hello', { stream: 'stable' });
  advance(30_000);

  manager.subscribe({ channel: 'b', only: ['item'] });
  const replacement = advance(250);
  expect(replacement).not.toBe(stable);
  replacement.close();
  replacement.onerror?.();
  expect(advance(999)).toBe(replacement);
  expect(advance(1)).not.toBe(replacement);
});

it('keeps the stream and pending reloads across a same-page remount', () => {
  const unsubscribe = manager.subscribe({ channel: 'diag', only: ['pings'] });
  const source = advance(250);
  source.emit('hello', { stream: 'first' });
  source.emit('invalidate', { channel: 'diag', key: null, event: 'ping', only: [] });
  source.emit('invalidate', { channel: 'diag', key: null, event: 'ping', only: [] });
  expect(reload.mock.calls).toEqual([[['pings']]]);
  // The page remounts: the old subscription ends, a new one starts.
  unsubscribe();
  manager.subscribe({ channel: 'diag', only: ['pings'] });
  source.emit('invalidate', { channel: 'diag', key: null, event: 'ping', only: [] });
  advance(1000);
  expect(FakeEventSource.instances).toHaveLength(1);
  expect(source.readyState).not.toBe(FakeEventSource.CLOSED);
  expect(reload.mock.calls).toEqual([[['pings']], [['pings']]]);
});

it('does not carry pending props to an unrelated later subscription', () => {
  const unsubscribe = manager.subscribe({ channel: 'a', only: ['old'] });
  manager.subscribe({ channel: 'b', only: ['b'] });
  const source = advance(250);
  source.emit('hello', { stream: 'first' });
  source.emit('invalidate', { channel: 'b', key: null, event: 'x', only: [] });
  source.emit('invalidate', { channel: 'a', key: null, event: 'x', only: [] });
  unsubscribe();
  advance(5000);
  manager.subscribe({ channel: 'a', only: ['new'] });
  advance(5000);
  expect(reload.mock.calls).toEqual([[['b']]]);
});

it('carries an invalidation that arrives while the page remounts', () => {
  const unsubscribe = manager.subscribe({ channel: 'diag', only: ['pings'] });
  const source = advance(250);
  source.emit('hello', { stream: 'first' });
  unsubscribe();
  source.emit('invalidate', { channel: 'diag', key: null, event: 'ping', only: [] });
  manager.subscribe({ channel: 'diag', only: ['pings'] });
  advance(1000);
  expect(reload.mock.calls).toEqual([[['pings']]]);
});

it('carries pending props only to a remount with the same props', () => {
  const unsubscribe = manager.subscribe({ channel: 'diag', only: ['old'] });
  const source = advance(250);
  source.emit('hello', { stream: 'first' });
  source.emit('invalidate', { channel: 'diag', key: null, event: 'ping', only: [] });
  source.emit('invalidate', { channel: 'diag', key: null, event: 'ping', only: [] });
  unsubscribe();
  manager.subscribe({ channel: 'diag', only: ['new'] });
  advance(1000);
  expect(reload.mock.calls).toEqual([[['old']]]);
});

it('merges pending props of identical subscriptions that remount together', () => {
  const first = manager.subscribe({ channel: 'diag', only: ['pings'] });
  const second = manager.subscribe({ channel: 'diag', only: ['pings'] });
  const source = advance(250);
  source.emit('hello', { stream: 'first' });
  source.emit('invalidate', { channel: 'diag', key: null, event: 'a', only: [] });
  source.emit('invalidate', { channel: 'diag', key: null, event: 'b', only: ['stats'] });
  first();
  source.emit('invalidate', { channel: 'diag', key: null, event: 'c', only: ['extra'] });
  second();
  manager.subscribe({ channel: 'diag', only: ['pings'] });
  advance(1000);
  expect(reload.mock.calls[1]?.[0]).toEqual(expect.arrayContaining(['stats', 'extra']));
});

it('does not reconnect a retry after the last subscription ends', () => {
  const unsubscribe = manager.subscribe({ channel: 'a', only: ['a'] });
  advance(250).emit('bye', { reason: 'expired' });
  unsubscribe();
  advance(30_000);
  expect(FakeEventSource.instances).toHaveLength(1);
  expect(manager.status).toBe('closed');
});

it('reloads on the first hello after a failed attempt, not after a clean first connect', () => {
  manager.subscribe({ channel: 'a', only: ['list'] });
  const refused = advance(250);
  refused.close();
  refused.onerror?.();
  const retried = advance(1000);
  expect(retried).not.toBe(refused);
  retried.emit('hello', { stream: 'second' });
  expect(reload).toHaveBeenCalledWith(['list']);
});

it('does not reload on a first hello that follows no failure', () => {
  manager.subscribe({ channel: 'a', only: ['list'] });
  advance(250).emit('hello', { stream: 'first' });
  advance(1000);
  expect(reload).not.toHaveBeenCalled();
});

it('reloads on the first hello after a native retry while connecting', () => {
  manager.subscribe({ channel: 'a', only: ['list'] });
  const source = advance(250);
  source.onerror?.();
  expect(manager.status).toBe('connecting');
  source.emit('hello', { stream: 'first' });
  expect(reload).toHaveBeenCalledWith(['list']);
});
