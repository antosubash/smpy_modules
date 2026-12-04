import { expect, it, vi } from 'vitest';
import { EventSourceImpl, FakeEventSource } from './eventSource-test-support';
import { RealtimeManager } from './manager';

it('keeps the EventSource URL bounded when more than 32 topics are registered', () => {
  vi.useFakeTimers();
  FakeEventSource.instances = [];
  const manager = new RealtimeManager({
    url: 'https://example.test/realtime/stream',
    throttleMs: 1000,
    reload: vi.fn(),
    EventSourceImpl,
  });
  try {
    manager.subscribe({ channel: '0-invalid', only: [] });
    const channel = 'a'.repeat(64);
    manager.subscribe({ channel: `${channel}a`, only: [] });
    manager.subscribe({ channel, key: 'a'.repeat(129), only: [] });
    manager.subscribe({ channel, only: [] });
    const keys = Array.from({ length: 100 }, (_, index) =>
      String(index).padStart(3, '0').padEnd(128, 'x'),
    );
    for (const key of keys) {
      manager.subscribe({ channel: 'records', key, only: ['record'] });
    }

    vi.advanceTimersByTime(250);
    const topics = new URL(FakeEventSource.latest().url).searchParams.getAll('c');
    expect(topics).toEqual([channel, ...keys.slice(0, 31).map((key) => `records:${key}`)]);
  } finally {
    manager.dispose();
    vi.useRealTimers();
  }
});
