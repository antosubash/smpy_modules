import { Window } from 'happy-dom';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { EventSourceImpl, FakeEventSource } from '../realtime/eventSource-test-support';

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
  vi.useFakeTimers();
  const window = new Window();
  vi.stubGlobal('window', window);
  vi.stubGlobal('document', window.document);
  vi.stubGlobal('EventSource', EventSourceImpl);
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  FakeEventSource.instances = [];
  root = createRoot(document.createElement('div'));
});

afterEach(() => {
  act(() => root.unmount());
  vi.unstubAllGlobals();
  vi.useRealTimers();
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
  expect(on.mock.calls.map(([name]) => name)).toEqual(['before', 'finish', 'navigate']);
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

function dispatchPageShow(persisted: boolean) {
  const event = new window.Event('pageshow');
  Object.defineProperty(event, 'persisted', { value: persisted });
  window.dispatchEvent(event);
}

function getNavigateHandler() {
  const call = on.mock.calls.find(([name]) => name === 'navigate');
  return call?.[1] as
    | ((event: { detail: { type: 'initial' | 'visit' | 'history' } }) => void)
    | undefined;
}

function SecondHook() {
  useRealtime({ channel: 'records.items', only: ['items'] });
  return null;
}

function DualHarness({ showSecond }: { showSecond: boolean }) {
  useRealtime({ channel: 'records.type', only: ['type'] });
  return showSecond ? <SecondHook /> : null;
}

it('does not trigger a history-restore reload on normal mount or non-history visits', () => {
  usePage.mockReturnValue({ props: { realtime: { enabled: true, url: '/realtime/stream' } } });
  act(() => root.render(<Harness report={vi.fn()} />));
  act(() => vi.advanceTimersByTime(250));
  const source = FakeEventSource.latest();
  act(() => source.emit('hello', { stream: 'stream-id' }));

  const onNavigate = getNavigateHandler();
  expect(onNavigate).toBeTypeOf('function');
  act(() => onNavigate?.({ detail: { type: 'initial' } }));
  act(() => onNavigate?.({ detail: { type: 'visit' } }));
  expect(reload).not.toHaveBeenCalled();
});

it('reloads subscribed props once on Inertia history restore', () => {
  usePage.mockReturnValue({ props: { realtime: { enabled: true, url: '/realtime/stream' } } });
  act(() => root.render(<Harness report={vi.fn()} />));
  act(() => vi.advanceTimersByTime(250));
  act(() => FakeEventSource.latest().emit('hello', { stream: 'stream-id' }));

  const onNavigate = getNavigateHandler();
  act(() => onNavigate?.({ detail: { type: 'history' } }));

  expect(reload).toHaveBeenCalledTimes(1);
  expect(reload).toHaveBeenCalledWith(
    expect.objectContaining({
      only: ['type'],
      preserveErrors: true,
    }),
  );
});

it('reloads on bfcache pageshow when persisted is true, and ignores persisted false', () => {
  usePage.mockReturnValue({ props: { realtime: { enabled: true, url: '/realtime/stream' } } });
  act(() => root.render(<Harness report={vi.fn()} />));
  act(() => vi.advanceTimersByTime(250));

  act(() => dispatchPageShow(false));
  expect(reload).not.toHaveBeenCalled();

  act(() => dispatchPageShow(true));
  expect(reload).toHaveBeenCalledTimes(1);
  expect(reload).toHaveBeenCalledWith(
    expect.objectContaining({
      only: ['type'],
      preserveErrors: true,
    }),
  );
});

it('cleans up history and pageshow listeners on unmount', () => {
  const stopNavigate = vi.fn();
  on.mockImplementation((name: string) => (name === 'navigate' ? stopNavigate : undefined));
  const removeSpy = vi.spyOn(window, 'removeEventListener');
  usePage.mockReturnValue({ props: { realtime: { enabled: true, url: '/realtime/stream' } } });

  act(() => root.render(<Harness report={vi.fn()} />));
  act(() => root.unmount());

  expect(stopNavigate).toHaveBeenCalledTimes(1);
  expect(removeSpy).toHaveBeenCalledWith('pageshow', expect.any(Function));

  act(() => dispatchPageShow(true));
  expect(reload).not.toHaveBeenCalled();
});

it('batches multiple subscriptions into one reload on history restore and keeps listeners until all unmount', () => {
  const stopNavigate = vi.fn();
  on.mockImplementation((name: string) => (name === 'navigate' ? stopNavigate : undefined));
  usePage.mockReturnValue({ props: { realtime: { enabled: true, url: '/realtime/stream' } } });

  act(() => root.render(<DualHarness showSecond={true} />));
  expect(on.mock.calls.filter(([name]) => name === 'navigate')).toHaveLength(1);

  const onNavigate = getNavigateHandler();
  act(() => onNavigate?.({ detail: { type: 'history' } }));
  expect(reload).toHaveBeenCalledTimes(1);
  expect(reload).toHaveBeenCalledWith(
    expect.objectContaining({
      only: expect.arrayContaining(['type', 'items']),
      preserveErrors: true,
    }),
  );
  expect(reload.mock.calls[0]?.[0].only).toHaveLength(2);

  // Unmounting one hook keeps listeners active for the remaining hook.
  act(() => root.render(<DualHarness showSecond={false} />));
  expect(stopNavigate).not.toHaveBeenCalled();

  // Unmounting the last hook cleans up listeners.
  act(() => root.unmount());
  expect(stopNavigate).toHaveBeenCalledTimes(1);
});
