import * as React from 'react';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';

import type { InertiaPageLike } from './ChatDrawerHost';

export type InertiaEventHandler = (event: { detail: { page: InertiaPageLike } }) => void;

(globalThis as unknown as { React: unknown }).React = React;
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

export function createInertiaRouterMock() {
  const listeners = new Map<string, Set<InertiaEventHandler>>();
  return {
    on(eventName: string, handler: InertiaEventHandler) {
      let bucket = listeners.get(eventName);
      if (!bucket) {
        bucket = new Set();
        listeners.set(eventName, bucket);
      }
      bucket.add(handler);
      return () => bucket?.delete(handler);
    },
    emit(eventName: 'success' | 'navigate', page: InertiaPageLike) {
      for (const fn of listeners.get(eventName) ?? []) fn({ detail: { page } });
    },
    clear() {
      listeners.clear();
    },
  };
}

export function pressDrawerShortcut(mod: 'ctrlKey' | 'metaKey') {
  return act(async () => {
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'K', shiftKey: true, [mod]: true }));
  });
}

export function makeJsonResponse(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

export function createDomMount() {
  let root: Root | undefined;
  let host: HTMLDivElement | undefined;

  return {
    get host() {
      return host;
    },
    async mount(node: React.ReactElement) {
      host = document.createElement('div');
      document.body.append(host);
      root = createRoot(host);
      await act(async () => {
        root?.render(node);
      });
    },
    cleanup() {
      act(() => root?.unmount());
      host?.remove();
      root = undefined;
      host = undefined;
    },
  };
}
