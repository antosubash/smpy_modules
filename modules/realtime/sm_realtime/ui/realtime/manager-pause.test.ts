import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { EventSourceImpl, FakeEventSource } from './eventSource-test-support';
import { RealtimeManager } from './manager';
import { type ClosedProbeResult, probeStreamStatus } from './probe';

const reload = vi.fn();
let probeResult: ClosedProbeResult;
let probe: ReturnType<
  typeof vi.fn<(url: string, signal: AbortSignal) => Promise<ClosedProbeResult>>
>;
let manager: RealtimeManager;

function advance(ms: number) {
  vi.advanceTimersByTime(ms);
  return FakeEventSource.latest();
}

beforeEach(() => {
  vi.useFakeTimers();
  FakeEventSource.instances = [];
  reload.mockClear();
  probeResult = 'retry';
  probe = vi.fn(async () => probeResult);
  manager = new RealtimeManager({
    url: '/realtime/stream',
    throttleMs: 1000,
    reload,
    EventSourceImpl,
    random: () => 0.5,
    probe,
  });
});

afterEach(() => {
  manager.dispose();
  vi.useRealTimers();
});

it('stops reconnecting when closed error probe reports 401 (auth) and resumes on resume()', async () => {
  probeResult = 'auth';
  manager.subscribe({ channel: 'a', only: ['list'] });
  const first = advance(250);
  first.close();
  first.onerror?.();
  await Promise.resolve();

  expect(probe).toHaveBeenCalledWith('/realtime/stream?c=a', expect.any(AbortSignal));
  expect(manager.status).toBe('closed');
  vi.advanceTimersByTime(60_000);
  expect(FakeEventSource.instances).toHaveLength(1);

  probeResult = 'retry';
  manager.resume();
  const resumed = advance(250);
  expect(resumed).not.toBe(first);
  expect(FakeEventSource.instances).toHaveLength(2);
  resumed.emit('hello', { stream: 'recovered' });
  expect(reload).toHaveBeenCalledWith(['list']);
});

it('resumes after auth pause on a new subscription', async () => {
  probeResult = 'auth';
  manager.subscribe({ channel: 'a', only: ['list'] });
  const first = advance(250);
  first.close();
  first.onerror?.();
  await Promise.resolve();
  vi.advanceTimersByTime(60_000);
  expect(FakeEventSource.instances).toHaveLength(1);

  probeResult = 'retry';
  manager.subscribe({ channel: 'b', only: ['detail'] });
  const second = advance(250);
  expect(second.url).toBe('/realtime/stream?c=a&c=b');
  expect(FakeEventSource.instances).toHaveLength(2);
});

it('stops reconnecting when closed error probe reports 204 (empty topics)', async () => {
  probeResult = 'empty';
  manager.subscribe({ channel: 'denied', only: ['list'] });
  const first = advance(250);
  first.close();
  first.onerror?.();
  await Promise.resolve();

  expect(manager.status).toBe('closed');
  vi.advanceTimersByTime(60_000);
  expect(FakeEventSource.instances).toHaveLength(1);

  // Adding a new topic resumes and connects with the updated URL.
  probeResult = 'retry';
  manager.subscribe({ channel: 'allowed', only: ['items'] });
  expect(advance(250).url).toBe('/realtime/stream?c=allowed&c=denied');
});

it('does not open an EventSource when all subscriptions have invalid topics', () => {
  manager.subscribe({ channel: 'INVALID!', only: ['list'] });
  vi.advanceTimersByTime(1000);
  expect(FakeEventSource.instances).toHaveLength(0);
  expect(manager.status).toBe('closed');
});

it('keeps retrying with backoff when probe reports retry', async () => {
  probeResult = 'retry';
  manager.subscribe({ channel: 'a', only: ['list'] });
  const first = advance(250);
  first.close();
  first.onerror?.();
  await Promise.resolve();

  expect(advance(999)).toBe(first);
  expect(advance(1)).not.toBe(first);
});

it('probeStreamStatus maps 401 to auth, 204 to empty, and other statuses or errors to retry', async () => {
  const signal = new AbortController().signal;
  const makeFetch = (status: number) =>
    vi.fn(async () => new Response(null, { status })) as unknown as typeof fetch;

  const authFetch = makeFetch(401);
  expect(await probeStreamStatus('/realtime/stream?c=a', signal, authFetch)).toBe('auth');
  expect(authFetch).toHaveBeenCalledWith('/realtime/stream?c=a', {
    method: 'HEAD',
    credentials: 'same-origin',
    signal,
  });
  expect(await probeStreamStatus('/realtime/stream?c=a', signal, makeFetch(204))).toBe('empty');
  expect(await probeStreamStatus('/realtime/stream?c=a', signal, makeFetch(429))).toBe('retry');
  expect(await probeStreamStatus('/realtime/stream?c=a', signal, makeFetch(500))).toBe('retry');
  expect(await probeStreamStatus('/realtime/stream?c=a', signal, makeFetch(200))).toBe('retry');
  const failing = vi.fn(async () => {
    throw new TypeError('network down');
  }) as unknown as typeof fetch;
  expect(await probeStreamStatus('/realtime/stream?c=a', signal, failing)).toBe('retry');
  expect(await probeStreamStatus('/realtime/stream?c=a', signal, undefined)).toBe('retry');
});

it('resumes after empty pause when removing a denied topic brings an allowed topic into the 32-topic cap', async () => {
  probeResult = 'empty';
  const unsubscribers = Array.from({ length: 32 }, (_, i) =>
    manager.subscribe({ channel: `a${String(i).padStart(2, '0')}`, only: ['list'] }),
  );
  manager.subscribe({ channel: 'z_allowed', only: ['items'] });
  const first = advance(250);
  expect(first.url).not.toContain('z_allowed');
  first.close();
  first.onerror?.();
  await Promise.resolve();
  expect(manager.status).toBe('closed');

  probeResult = 'retry';
  unsubscribers[0]();
  const second = advance(250);
  expect(second.url).toContain('z_allowed');
  expect(FakeEventSource.instances).toHaveLength(2);
});

it('discards an obsolete 204 probe when a denied topic is removed before the probe resolves', async () => {
  let resolveProbe!: (result: ClosedProbeResult) => void;
  probe.mockImplementation(
    () =>
      new Promise<ClosedProbeResult>((resolve) => {
        resolveProbe = resolve;
      }),
  );
  const unsubscribers = Array.from({ length: 32 }, (_, i) =>
    manager.subscribe({ channel: `a${String(i).padStart(2, '0')}`, only: ['list'] }),
  );
  manager.subscribe({ channel: 'z_allowed', only: ['items'] });
  const first = advance(250);
  first.close();
  first.onerror?.();

  // Remove a denied topic while the old HEAD probe is still in flight.
  unsubscribers[0]();
  resolveProbe('empty');
  await Promise.resolve();

  const second = advance(1000);
  expect(second).not.toBe(first);
  expect(second.url).toContain('z_allowed');
});

it('waits for a slow 401 probe instead of aborting it when the retry timer fires first', async () => {
  let resolveProbe!: (result: ClosedProbeResult) => void;
  probe.mockImplementation(
    () =>
      new Promise<ClosedProbeResult>((resolve) => {
        resolveProbe = resolve;
      }),
  );
  manager.subscribe({ channel: 'a', only: ['list'] });
  const first = advance(250);
  first.close();
  first.onerror?.();

  // Retry timer fires at 1000ms while probe is still pending — must not open a second EventSource.
  vi.advanceTimersByTime(1500);
  expect(FakeEventSource.instances).toHaveLength(1);

  resolveProbe('auth');
  await Promise.resolve();
  vi.advanceTimersByTime(60_000);
  expect(FakeEventSource.instances).toHaveLength(1);
  expect(manager.status).toBe('closed');
});

it('connects immediately when a slow retry probe resolves after the retry timer already fired', async () => {
  let resolveProbe!: (result: ClosedProbeResult) => void;
  probe.mockImplementation(
    () =>
      new Promise<ClosedProbeResult>((resolve) => {
        resolveProbe = resolve;
      }),
  );
  manager.subscribe({ channel: 'a', only: ['list'] });
  const first = advance(250);
  first.close();
  first.onerror?.();

  vi.advanceTimersByTime(1500);
  expect(FakeEventSource.instances).toHaveLength(1);

  resolveProbe('retry');
  await Promise.resolve();
  expect(FakeEventSource.instances).toHaveLength(2);
  expect(FakeEventSource.latest()).not.toBe(first);
});

it('reconnects when resume() interrupts a retry waiting on an in-flight probe', async () => {
  let probeSignal!: AbortSignal;
  probe.mockImplementation(
    (_url, signal) =>
      new Promise<ClosedProbeResult>(() => {
        probeSignal = signal;
      }),
  );
  manager.subscribe({ channel: 'a', only: ['list'] });
  const first = advance(250);
  first.close();
  first.onerror?.();

  vi.advanceTimersByTime(1500);
  expect(FakeEventSource.instances).toHaveLength(1);
  expect(probeSignal.aborted).toBe(false);

  manager.resume();
  expect(probeSignal.aborted).toBe(true);
  const resumed = advance(250);
  expect(resumed).not.toBe(first);
  expect(FakeEventSource.instances).toHaveLength(2);
});

it('caps retry backoff base at 30s with low and high jitter bounds', async () => {
  const { RetryBackoff } = await import('./retry');
  const low = new RetryBackoff(() => 0);
  const high = new RetryBackoff(() => 1);
  const lowCb = vi.fn();
  const highCb = vi.fn();

  // Advance past attempt 5 (2^5 = 32s > 30s cap) to hit saturation.
  for (let i = 0; i < 6; i++) {
    low.schedule(lowCb);
    high.schedule(highCb);
  }
  lowCb.mockClear();
  highCb.mockClear();

  low.schedule(lowCb);
  vi.advanceTimersByTime(14_999);
  expect(lowCb).not.toHaveBeenCalled();
  vi.advanceTimersByTime(1);
  expect(lowCb).toHaveBeenCalledTimes(1);

  high.schedule(highCb);
  vi.advanceTimersByTime(44_999);
  expect(highCb).not.toHaveBeenCalled();
  vi.advanceTimersByTime(1);
  expect(highCb).toHaveBeenCalledTimes(1);
});
