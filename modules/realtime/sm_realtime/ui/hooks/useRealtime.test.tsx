import { act } from 'react';
import type { Root } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { FakeEventSource } from '../realtime/eventSource-test-support';
import { setupHookDom, teardownHookDom } from './hook-test-support';

const { on, reload, usePage } = vi.hoisted(() => ({
  on: vi.fn(),
  reload: vi.fn(),
  usePage: vi.fn(),
}));
vi.mock('@inertiajs/react', () => ({ router: { on, reload }, usePage }));

let root: Root;
let realtimeHeaders: typeof import('../../index').realtimeHeaders;
let useRealtime: typeof import('../../index').useRealtime;

beforeEach(async () => {
  vi.resetModules();
  on.mockReset();
  reload.mockReset();
  ({ realtimeHeaders, useRealtime } = await import('../../index'));
  root = setupHookDom();
});

afterEach(() => {
  teardownHookDom(root);
});

function Harness({ report }: { report: (status: string) => void }) {
  report(useRealtime({ channel: 'records.type', only: ['type'] }).status);
  return null;
}

it('no_shared_prop_is_noop', () => {
  usePage.mockReturnValue({ props: {} });
  const report = vi.fn();
  act(() => root.render(<Harness report={report} />));
  act(() => vi.advanceTimersByTime(1000));
  expect(report).toHaveBeenLastCalledWith('idle');
  expect(FakeEventSource.instances).toHaveLength(0);
  expect(on).not.toHaveBeenCalled();
});

it('headers_include_stream_id_after_hello', () => {
  usePage.mockReturnValue({ props: { realtime: { enabled: true, url: '/realtime/stream' } } });
  const report = vi.fn();
  act(() => root.render(<Harness report={report} />));
  act(() => vi.advanceTimersByTime(250));
  const source = FakeEventSource.latest();
  expect(realtimeHeaders()).toEqual({});
  act(() => source.emit('hello', { stream: 'stream-id' }));
  expect(report).toHaveBeenLastCalledWith('open');
  expect(realtimeHeaders()).toEqual({ 'X-SM-Realtime-Stream': 'stream-id' });
  expect(on.mock.calls.map(([name]) => name)).toEqual([
    'before',
    'finish',
    'success',
    'error',
    'navigate',
  ]);
  const visit = { headers: { Existing: 'value' } };
  on.mock.calls[0]?.[1]({ detail: { visit } });
  expect(visit.headers).toEqual({ Existing: 'value', 'X-SM-Realtime-Stream': 'stream-id' });
  act(() =>
    source.emit('invalidate', {
      channel: 'records.type',
      key: null,
      event: 'updated',
      only: ['type'],
    }),
  );
  expect(reload).toHaveBeenCalledWith(
    expect.objectContaining({
      only: ['type'],
      onFinish: expect.any(Function),
      preserveErrors: true,
    }),
  );
  usePage.mockReturnValue({ props: {} });
  act(() => root.render(<Harness report={report} />));
  expect(report).toHaveBeenLastCalledWith('idle');
  act(() => vi.advanceTimersByTime(1000)); // the remount grace period
  expect(source.readyState).toBe(FakeEventSource.CLOSED);
  expect(realtimeHeaders()).toEqual({});
});

it('allows a later invalidation to reload after a visit is vetoed', async () => {
  usePage.mockReturnValue({
    props: { realtime: { enabled: true, url: '/realtime/stream', throttleMs: 100 } },
  });
  let veto = true;
  reload.mockClear();
  // Inertia returns without any callback when a before listener vetoes the
  // visit; a started visit hands out its cancel token synchronously.
  reload.mockImplementation(({ onCancelToken, onFinish }) => {
    if (veto) return;
    onCancelToken({ cancel: vi.fn() });
    onFinish();
  });

  try {
    act(() => root.render(<Harness report={vi.fn()} />));
    act(() => vi.advanceTimersByTime(250));
    const source = FakeEventSource.latest();
    const event = { channel: 'records.type', key: null, event: 'updated', only: ['type'] };
    act(() => source.emit('hello', { stream: 'stream-id' }));
    act(() => source.emit('invalidate', event));
    expect(reload).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(100);

    veto = false;
    act(() => source.emit('invalidate', event));
    expect(reload).toHaveBeenCalledTimes(2);
  } finally {
    reload.mockReset();
  }
});

it('replaces the stream when the tenant URL changes with the same topic', () => {
  const report = vi.fn();
  usePage.mockReturnValue({
    props: { realtime: { enabled: true, url: '/realtime/stream?t=first' } },
  });
  act(() => root.render(<Harness report={report} />));
  act(() => vi.advanceTimersByTime(250));
  const previous = FakeEventSource.latest();
  expect(previous.url).toBe('/realtime/stream?t=first&c=records.type');
  act(() => previous.emit('hello', { stream: 'first-stream' }));

  usePage.mockReturnValue({
    props: { realtime: { enabled: true, url: '/realtime/stream?t=second' } },
  });
  act(() => root.render(<Harness report={report} />));
  expect(previous.readyState).toBe(FakeEventSource.CLOSED);
  expect(realtimeHeaders()).toEqual({});
  act(() => vi.advanceTimersByTime(250));
  expect(FakeEventSource.latest().url).toBe('/realtime/stream?t=second&c=records.type');
});

it('stops retrying on 401 and resumes on the next Inertia navigate event', async () => {
  const fetchMock = vi.fn(async () => new Response(null, { status: 401 }));
  vi.stubGlobal('fetch', fetchMock);
  usePage.mockReturnValue({ props: { realtime: { enabled: true, url: '/realtime/stream' } } });
  const report = vi.fn();
  act(() => root.render(<Harness report={report} />));
  act(() => vi.advanceTimersByTime(250));
  const first = FakeEventSource.latest();
  await act(async () => {
    first.close();
    first.onerror?.();
    await Promise.resolve();
  });
  expect(fetchMock).toHaveBeenCalledWith(
    '/realtime/stream?c=records.type',
    expect.objectContaining({ method: 'HEAD', credentials: 'same-origin' }),
  );
  expect(report).toHaveBeenLastCalledWith('closed');
  act(() => vi.advanceTimersByTime(60_000));
  expect(FakeEventSource.instances).toHaveLength(1);

  const navigateHandler = on.mock.calls.find(([name]) => name === 'navigate')?.[1];
  expect(navigateHandler).toBeTypeOf('function');
  act(() => navigateHandler?.({ detail: { type: 'visit' } }));
  act(() => vi.advanceTimersByTime(250));
  expect(FakeEventSource.instances).toHaveLength(2);
  expect(FakeEventSource.latest()).not.toBe(first);
});

it('resumes after a 204 pause on a same-URL Inertia success event (replacement visit)', async () => {
  const fetchMock = vi.fn(async () => new Response(null, { status: 204 }));
  vi.stubGlobal('fetch', fetchMock);
  usePage.mockReturnValue({ props: { realtime: { enabled: true, url: '/realtime/stream' } } });
  const report = vi.fn();
  act(() => root.render(<Harness report={report} />));
  act(() => vi.advanceTimersByTime(250));
  const first = FakeEventSource.latest();
  await act(async () => {
    first.close();
    first.onerror?.();
    await Promise.resolve();
  });
  expect(report).toHaveBeenLastCalledWith('closed');
  act(() => vi.advanceTimersByTime(60_000));
  expect(FakeEventSource.instances).toHaveLength(1);

  const successHandler = on.mock.calls.find(([name]) => name === 'success')?.[1];
  expect(successHandler).toBeTypeOf('function');
  act(() => successHandler?.({ detail: { page: {} } }));
  act(() => vi.advanceTimersByTime(250));
  expect(FakeEventSource.instances).toHaveLength(2);
  expect(FakeEventSource.latest()).not.toBe(first);

  // Also resumes on validation-error replacement visits (Inertia emits 'error' instead of 'success').
  const second = FakeEventSource.latest();
  await act(async () => {
    second.close();
    second.onerror?.();
    await Promise.resolve();
  });
  const errorHandler = on.mock.calls.find(([name]) => name === 'error')?.[1];
  expect(errorHandler).toBeTypeOf('function');
  act(() => errorHandler?.({ detail: { errors: { name: 'Required' } } }));
  act(() => vi.advanceTimersByTime(250));
  expect(FakeEventSource.instances).toHaveLength(3);
});
