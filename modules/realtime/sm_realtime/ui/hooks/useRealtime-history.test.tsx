import type { Page } from '@inertiajs/core';
import { Window } from 'happy-dom';
import { act, type ComponentType, Suspense, use } from 'react';
import { flushSync } from 'react-dom';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { EventSourceImpl, FakeEventSource } from '../realtime/eventSource-test-support';

let win: Window;
let root: Root;
let useRealtimeFn: typeof import('../../index').useRealtime;
let suspenseGate: Promise<void>;

const REALTIME_PROPS = { realtime: { enabled: true, url: '/realtime/stream', throttleMs: 100 } };

function makePage(component: string, url: string, props: Record<string, unknown> = {}): Page {
  return {
    component,
    url,
    props: { errors: {}, ...props },
    version: 'test',
    flash: {},
    encryptHistory: false,
    clearHistory: false,
    rememberedState: {},
    rescuedProps: [],
  };
}

function PlainPage() {
  return null;
}

function ReadyPage() {
  useRealtimeFn({ channel: 'records.ready', only: ['readyItems'] });
  return null;
}

function SecondReadyPage() {
  useRealtimeFn({ channel: 'records.second', only: ['secondItems'] });
  return null;
}

function DelayedSubscriber() {
  use(suspenseGate);
  useRealtimeFn({ channel: 'records.lazy', only: ['lazyItems'] });
  return null;
}

function SuspendedPage() {
  return (
    <Suspense fallback={null}>
      <DelayedSubscriber />
    </Suspense>
  );
}

const PAGES: Record<string, ComponentType> = {
  PlainPage,
  ReadyPage,
  SecondReadyPage,
  SuspendedPage,
};

beforeEach(() => {
  vi.resetModules();
  win = new Window({ url: 'http://localhost/ready' });
  win.scrollTo = () => {};
  vi.stubGlobal('window', win);
  vi.stubGlobal('document', win.document);
  vi.stubGlobal('location', win.location);
  vi.stubGlobal('history', win.history);
  vi.stubGlobal('CustomEvent', win.CustomEvent);
  vi.stubGlobal('PopStateEvent', win.PopStateEvent);
  vi.stubGlobal('HTMLElement', win.HTMLElement);
  vi.stubGlobal('Element', win.Element);
  vi.stubGlobal('sessionStorage', win.sessionStorage);
  vi.stubGlobal('localStorage', win.localStorage);
  vi.stubGlobal('EventSource', EventSourceImpl);
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  FakeEventSource.instances = [];
  root = createRoot(document.createElement('div'));
});

afterEach(async () => {
  act(() => root.unmount());
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  await win.close();
});

async function popTo(component: string, url: string, props: Record<string, unknown> = {}) {
  const state = { page: makePage(component, url, props) };
  win.history.replaceState(state, '', url);
  await act(async () => {
    win.dispatchEvent(new win.PopStateEvent('popstate', { state }));
    await new Promise((r) => setTimeout(r, 40));
  });
}

it('reloads subscribed props via the real Inertia adapter for both ready and Suspense-delayed pages on history Back', async () => {
  const { App, router } = await import('@inertiajs/react');
  ({ useRealtime: useRealtimeFn } = await import('../../index'));

  const reloadSpy = vi.spyOn(router, 'reload').mockImplementation((options) => {
    options?.onCancelToken?.({ cancel: vi.fn() });
    options?.onFinish?.({} as never);
  });

  let releaseSuspense!: () => void;
  suspenseGate = new Promise<void>((resolve) => {
    releaseSuspense = resolve;
  });

  await act(async () => {
    flushSync(() => {
      root.render(
        <App
          initialPage={makePage('ReadyPage', '/ready', REALTIME_PROPS)}
          initialComponent={ReadyPage}
          resolveComponent={(name) => PAGES[name]}
        />,
      );
    });
    await new Promise((r) => setTimeout(r, 40));
  });
  expect(reloadSpy).not.toHaveBeenCalled();

  // Navigate to a non-realtime page, then Back to ReadyPage, then immediately Back to SecondReadyPage.
  await popTo('PlainPage', '/plain');
  reloadSpy.mockClear();

  await popTo('ReadyPage', '/ready', REALTIME_PROPS);
  expect(reloadSpy).toHaveBeenCalledTimes(1);
  expect(reloadSpy).toHaveBeenCalledWith(
    expect.objectContaining({ only: ['readyItems'], preserveErrors: true }),
  );

  // Consecutive history restore must reload SecondReadyPage exactly once (even after throttle cooldown).
  reloadSpy.mockClear();
  await popTo('SecondReadyPage', '/second', REALTIME_PROPS);
  await new Promise((r) => setTimeout(r, 150));
  expect(reloadSpy).toHaveBeenCalledTimes(1);
  expect(reloadSpy).toHaveBeenCalledWith(
    expect.objectContaining({ only: ['secondItems'], preserveErrors: true }),
  );

  // Navigate to a non-realtime page, then Back to SuspendedPage whose subscriber resolves after navigate.
  await popTo('PlainPage', '/plain');
  reloadSpy.mockClear();

  await popTo('SuspendedPage', '/suspended', REALTIME_PROPS);
  expect(reloadSpy).not.toHaveBeenCalled();

  // A background prefetch on the restored page must not clear restore state for the delayed subscriber.
  document.dispatchEvent(
    new CustomEvent('inertia:before', {
      detail: { visit: { prefetch: true, only: [], headers: {} } },
    }),
  );

  // Reveal the Suspense boundary after navigate(history) has already fired.
  await act(async () => {
    releaseSuspense();
    await new Promise((r) => setTimeout(r, 150));
  });

  expect(reloadSpy).toHaveBeenCalledTimes(1);
  expect(reloadSpy).toHaveBeenCalledWith(
    expect.objectContaining({ only: ['lazyItems'], preserveErrors: true }),
  );
});
