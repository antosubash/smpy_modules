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
let useRealtime: typeof import('../../index').useRealtime;

beforeEach(async () => {
  vi.resetModules();
  on.mockReset();
  reload.mockReset();
  ({ useRealtime } = await import('../../index'));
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

function Harness() {
  useRealtime({ channel: 'records.type', only: ['type'] });
  return null;
}

function SecondHook() {
  useRealtime({ channel: 'records.items', only: ['items'] });
  return null;
}

function DualHarness({ showSecond }: { showSecond: boolean }) {
  useRealtime({ channel: 'records.type', only: ['type'] });
  return showSecond ? <SecondHook /> : null;
}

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

it('does not trigger a history-restore reload on normal mount or non-history visits', () => {
  usePage.mockReturnValue({ props: { realtime: { enabled: true, url: '/realtime/stream' } } });
  act(() => root.render(<Harness />));
  act(() => vi.advanceTimersByTime(250));
  act(() => FakeEventSource.latest().emit('hello', { stream: 'stream-id' }));

  const onNavigate = getNavigateHandler();
  expect(onNavigate).toBeTypeOf('function');
  act(() => onNavigate?.({ detail: { type: 'initial' } }));
  act(() => onNavigate?.({ detail: { type: 'visit' } }));
  expect(reload).not.toHaveBeenCalled();
});

it('reloads subscribed props once on Inertia history restore', () => {
  usePage.mockReturnValue({ props: { realtime: { enabled: true, url: '/realtime/stream' } } });
  act(() => root.render(<Harness />));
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
  act(() => root.render(<Harness />));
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

it('cleans up pageshow listener on unmount and keeps navigate listener active for future history restores', () => {
  const removeSpy = vi.spyOn(window, 'removeEventListener');
  usePage.mockReturnValue({ props: { realtime: { enabled: true, url: '/realtime/stream' } } });

  act(() => root.render(<Harness />));
  act(() => root.unmount());

  expect(removeSpy).toHaveBeenCalledWith('pageshow', expect.any(Function));

  act(() => dispatchPageShow(true));
  expect(reload).not.toHaveBeenCalled();
});

it('batches multiple subscriptions into one reload on history restore and keeps pageshow listener until all unmount', () => {
  const removeSpy = vi.spyOn(window, 'removeEventListener');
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

  // Unmounting one hook keeps pageshow active for the remaining hook.
  act(() => root.render(<DualHarness showSecond={false} />));
  expect(removeSpy).not.toHaveBeenCalledWith('pageshow', expect.any(Function));

  // Unmounting the last hook cleans up the pageshow listener.
  act(() => root.unmount());
  expect(removeSpy).toHaveBeenCalledWith('pageshow', expect.any(Function));
});

it('throttles repeated history restores during an active cooldown window', () => {
  usePage.mockReturnValue({
    props: { realtime: { enabled: true, url: '/realtime/stream', throttleMs: 1000 } },
  });
  reload.mockImplementation(({ onCancelToken, onFinish }) => {
    onCancelToken?.({ cancel: vi.fn() });
    onFinish?.();
  });
  act(() => root.render(<Harness />));

  const onNavigate = getNavigateHandler();
  act(() => onNavigate?.({ detail: { type: 'history' } }));
  expect(reload).toHaveBeenCalledTimes(1);

  // Repeated history restores inside the throttle window coalesce to one trailing reload.
  act(() => onNavigate?.({ detail: { type: 'history' } }));
  act(() => onNavigate?.({ detail: { type: 'history' } }));
  expect(reload).toHaveBeenCalledTimes(1);

  act(() => vi.advanceTimersByTime(999));
  expect(reload).toHaveBeenCalledTimes(1);

  act(() => vi.advanceTimersByTime(1));
  expect(reload).toHaveBeenCalledTimes(2);
});
