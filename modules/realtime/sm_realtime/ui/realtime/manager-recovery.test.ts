// Catch-up reloads after a failed or interrupted first connect (QA BUG-001).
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
    probe: () => 'retry',
  });
});

afterEach(() => {
  manager.dispose();
  vi.useRealTimers();
});

it('reloads on the first hello after a failed attempt closes the source', () => {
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

it('treats a bye before the first hello as a failed attempt', () => {
  manager.subscribe({ channel: 'a', only: ['list'] });
  const first = advance(250);
  first.emit('bye', { reason: 'shutdown' });
  const retried = advance(1000);
  expect(retried).not.toBe(first);
  retried.emit('hello', { stream: 'second' });
  expect(reload).toHaveBeenCalledWith(['list']);
});

it('carries a recovery reload to a page that remounts during the grace period', () => {
  const unsubscribe = manager.subscribe({ channel: 'a', only: ['list'] });
  const source = advance(250);
  source.onerror?.();
  unsubscribe();
  source.emit('hello', { stream: 'first' });
  expect(reload).not.toHaveBeenCalled();
  manager.subscribe({ channel: 'a', only: ['list'] });
  advance(1000);
  expect(reload).toHaveBeenCalledWith(['list']);
});

it('coalesces carried invalidations and history resync into a single reload', () => {
  const unsubscribe = manager.subscribe({ channel: 'a', only: ['list'] });
  const source = advance(250);
  source.emit('hello', { stream: 'first' });
  unsubscribe();
  source.emit('invalidate', { channel: 'a', key: null, event: 'updated', only: ['detail'] });
  expect(reload).not.toHaveBeenCalled();

  manager.subscribe({ channel: 'a', only: ['list'] }, { resync: true });
  expect(reload).toHaveBeenCalledTimes(1);
  expect(reload).toHaveBeenCalledWith(['detail', 'list']);

  // No trailing duplicate reload once the throttle window expires.
  advance(1000);
  expect(reload).toHaveBeenCalledTimes(1);
});
