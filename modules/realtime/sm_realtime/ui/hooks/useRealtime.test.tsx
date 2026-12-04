import { Window } from 'happy-dom';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { realtimeHeaders, useRealtime } from '../../index';
import { EventSourceImpl, FakeEventSource } from '../realtime/eventSource-test-support';

const { on, reload, usePage } = vi.hoisted(() => ({
  on: vi.fn(),
  reload: vi.fn(),
  usePage: vi.fn(),
}));
vi.mock('@inertiajs/react', () => ({ router: { on, reload }, usePage }));

let root: Root;

beforeEach(() => {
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
  expect(on).toHaveBeenCalledTimes(1);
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
  expect(reload).toHaveBeenCalledWith({ only: ['type'], onFinish: expect.any(Function) });
  usePage.mockReturnValue({ props: {} });
  act(() => root.render(<Harness report={report} />));
  expect(report).toHaveBeenLastCalledWith('idle');
  expect(source.readyState).toBe(FakeEventSource.CLOSED);
  expect(realtimeHeaders()).toEqual({});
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
